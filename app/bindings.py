"""Operator-owned authority. UI drafts cannot expand its delivery permissions."""
import ipaddress
from pathlib import Path
from pydantic import Field
from .config import Model, Profile, Config, load_document


class Account(Model):
    profile: Profile
    networks: list[str] = Field(min_length=1)
    senders: list[str] = Field(min_length=1)
    recipients: list[str] = Field(default_factory=list)


class Bindings(Model):
    accounts: list[Account] = Field(min_length=1, max_length=50)

    def check(self, config: Config):
        accounts = {a.profile.id: a for a in self.accounts}
        if len(accounts) != len(self.accounts):
            raise ValueError('Duplicate account')
        for profile in config.profiles:
            if profile.id not in accounts or profile != accounts[profile.id].profile:
                raise ValueError('Account binding mismatch')
        for host in config.hosts:
            account = accounts[host.profile]
            if not host.sender or host.sender not in account.senders:
                raise ValueError('Sender outside account policy')
            for cidr in host.networks:
                network = ipaddress.ip_network(cidr)
                if not any(network.version == (allowed := ipaddress.ip_network(n)).version and network.subnet_of(allowed) for n in account.networks):
                    raise ValueError('Source outside account policy')
        return config

    def delivery(self, profile, sender, recipient):
        account = next((a for a in self.accounts if a.profile.id == profile.id), None)
        if not account or account.profile != profile:
            raise ValueError('Unknown account')
        if sender and sender not in account.senders:
            raise ValueError('Sender outside account policy')
        if account.recipients and recipient not in account.recipients:
            raise ValueError('Recipient outside account policy')


def read_bindings(path='/policy/accounts.yml'):
    return Bindings.model_validate(load_document(Path(path).read_text()))
