"""Operator-owned authority. UI drafts cannot expand its delivery permissions."""

from enum import StrEnum
import hashlib
import ipaddress
import json
from pathlib import Path
import re
from pydantic import Field, field_validator
from .config import Model, Profile, Config, Host, mailbox, load_document

GENERATED_CREDENTIAL = re.compile(r"gui_([a-z][a-z0-9_-]{0,39})_[0-9a-f]{32}")


class DeliveryPolicyReason(StrEnum):
    ACCOUNT_MISMATCH = "account_mismatch"
    SENDER_DENIED = "sender_denied"
    RECIPIENT_DENIED = "recipient_denied"
    RETURN_ACCOUNT_NOT_UNIQUE = "return_account_not_unique"


class DeliveryPolicyError(ValueError):
    def __init__(self, reason: DeliveryPolicyReason, message: str):
        self.reason = reason
        super().__init__(message)


class Account(Model):
    profile: Profile
    networks: list[str] = Field(min_length=1, max_length=32)
    senders: list[str] = Field(min_length=1, max_length=1000)
    recipients: list[str] = Field(default_factory=list, max_length=1000)

    @field_validator("networks")
    @classmethod
    def networks_valid(cls, values):
        return Host.validate_networks(values)

    @field_validator("senders", "recipients")
    @classmethod
    def addresses_valid(cls, values):
        return [mailbox(value) for value in values]

    def check_recipient(self, recipient):
        if self.recipients and recipient not in self.recipients:
            raise DeliveryPolicyError(
                DeliveryPolicyReason.RECIPIENT_DENIED,
                "Recipient outside account policy",
            )


class Bindings(Model):
    accounts: list[Account] = Field(min_length=1, max_length=50)

    def check(self, config: Config):
        accounts = {a.profile.id: a for a in self.accounts}
        if len(accounts) != len(self.accounts):
            raise ValueError("Duplicate account")
        for profile in config.profiles:
            if profile.id not in accounts or profile != accounts[profile.id].profile:
                raise ValueError("Account binding mismatch")
        for host in config.hosts:
            account = accounts[host.profile]
            if not host.sender or host.sender not in account.senders:
                raise ValueError("Sender outside account policy")
            for cidr in host.networks:
                network = ipaddress.ip_network(cidr)
                if not any(
                    network.version == (allowed := ipaddress.ip_network(n)).version
                    and network.subnet_of(allowed)
                    for n in account.networks
                ):
                    raise ValueError("Source outside account policy")
        return config

    def delivery(self, profile, sender, recipient):
        account = next((a for a in self.accounts if a.profile.id == profile.id), None)
        if not account or account.profile != profile:
            raise DeliveryPolicyError(
                DeliveryPolicyReason.ACCOUNT_MISMATCH, "Unknown account"
            )
        if sender not in account.senders:
            raise DeliveryPolicyError(
                DeliveryPolicyReason.SENDER_DENIED, "Sender outside account policy"
            )
        account.check_recipient(recipient)

    def bounce_profile(self, profiles, recipient):
        # The envelope recipient must be an allowed original sender. Neither a
        # route header nor the recipient allowlist can resolve an ambiguous owner.
        matches = [
            account
            for account in self.accounts
            if account.profile in profiles and recipient in account.senders
        ]
        if len(matches) != 1:
            raise DeliveryPolicyError(
                DeliveryPolicyReason.RETURN_ACCOUNT_NOT_UNIQUE,
                "No unique return account",
            )
        account = matches[0]
        account.check_recipient(recipient)
        return account.profile


def read_bindings(path="/policy/accounts.yml"):
    return Bindings.model_validate(load_document(Path(path).read_text()))


def profile_digest(profile):
    return hashlib.sha256(
        json.dumps(profile.model_dump(), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def generated_credential(profile):
    filename = Path(profile.secret_file).name
    match = GENERATED_CREDENTIAL.fullmatch(filename)
    if (
        profile.binding_version
        and profile.secret_file == "/run/secrets/" + filename
        and match
        and match[1] == profile.id
    ):
        return filename
    return None


def resolve_account(profile, path=Path("/policy/accounts.yml"), allow_versions=True):
    path = Path(path)
    digest = profile_digest(profile)
    if allow_versions:
        if (path.parent / "retired-accounts" / (digest + ".txt")).exists():
            raise ValueError("Account version retired")
        filename = Path(profile.secret_file).name
        if (
            profile.secret_file == "/run/secrets/" + filename
            and (path.parent / "retired-credentials" / filename).is_file()
        ):
            raise ValueError("Credential retired")
    version = path.parent / "account-versions" / profile.id / (digest + ".yml")
    if allow_versions and version.exists():
        if (
            any(
                p.is_symlink() for p in (version, version.parent, version.parent.parent)
            )
            or version.stat().st_size > 131072
        ):
            raise ValueError("Invalid account version")
        account = Account.model_validate(load_document(version.read_text()))
        if account.profile != profile:
            raise DeliveryPolicyError(
                DeliveryPolicyReason.ACCOUNT_MISMATCH, "Account binding mismatch"
            )
        return account
    for account in read_bindings(path).accounts:
        if account.profile == profile:
            return account
    raise DeliveryPolicyError(
        DeliveryPolicyReason.ACCOUNT_MISMATCH, "Account binding mismatch"
    )


class PolicyResolver:
    def __init__(self, path=Path("/policy/accounts.yml"), allow_versions=True):
        self.path = Path(path)
        self.allow_versions = allow_versions

    def active_bindings(self, profiles):
        return Bindings(
            accounts=[
                resolve_account(p, self.path, self.allow_versions) for p in profiles
            ]
        )

    def check(self, config):
        return self.active_bindings(config.profiles).check(config)

    def delivery(self, profile, sender, recipient):
        account = resolve_account(profile, self.path, self.allow_versions)
        Bindings(accounts=[account]).delivery(profile, sender, recipient)

    def bounce_profile(self, profiles, recipient):
        return self.active_bindings(profiles).bounce_profile(profiles, recipient)
