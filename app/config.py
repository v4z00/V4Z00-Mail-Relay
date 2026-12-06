"""One strict, secret-free configuration contract for UI, API and SMTP."""

import hashlib
import ipaddress
import re
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def mailbox(value: str) -> str:
    if not re.fullmatch(
        r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}", value
    ):
        raise ValueError("Ungültige Mailadresse")
    return value


class Profile(Model):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,39}$")
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["m365", "google", "smtp"] = "m365"
    server: str = Field(
        default="smtp.office365.com", pattern=r"^[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}$"
    )
    port: int = Field(default=587, ge=1, le=65535)
    security: Literal["starttls", "tls"] = "starttls"
    username: str = ""
    secret_file: str = ""
    binding_version: str = Field(default="", pattern=r"^(?:[0-9a-f]{32})?$")
    certificate_thumbprint: str = ""
    tenant_id: str = ""
    client_id: str = ""

    @model_validator(mode="after")
    def check_auth(self):
        if self.username and self.kind in ("m365", "google"):
            mailbox(self.username)
        elif self.username and (
            len(self.username) > 128
            or not self.username.isascii()
            or any(ord(c) < 33 for c in self.username)
        ):
            raise ValueError("Ungültiger SMTP-Benutzername")
        if self.secret_file and not re.fullmatch(
            r"/run/secrets/(?:accounts/)?[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", self.secret_file
        ):
            raise ValueError(
                "Secrets ausschließlich als /run/secrets/DATEI referenzieren"
            )
        if self.certificate_thumbprint and (
            self.kind != "m365"
            or not re.fullmatch(r"[a-fA-F0-9]{40}", self.certificate_thumbprint)
        ):
            raise ValueError("Invalid certificate thumbprint")
        if self.kind == "m365":
            for value in (self.tenant_id, self.client_id):
                if not re.fullmatch(
                    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                    value,
                ):
                    raise ValueError("M365 benötigt Tenant-ID und Client-ID als UUID")
            if not self.username or not self.secret_file:
                raise ValueError("M365 benötigt Anmeldepostfach und App-Secret-Datei")
            if (
                self.server != "smtp.office365.com"
                or self.port != 587
                or self.security != "starttls"
            ):
                raise ValueError(
                    "M365-Profil verwendet smtp.office365.com:587 mit STARTTLS"
                )
        elif self.kind == "google":
            if not self.username or not self.secret_file:
                raise ValueError(
                    "Google benötigt Anmeldepostfach und OAuth-Secret-Datei"
                )
            if (
                self.server != "smtp.gmail.com"
                or self.port != 587
                or self.security != "starttls"
            ):
                raise ValueError(
                    "Google-Profil verwendet smtp.gmail.com:587 mit STARTTLS"
                )
        elif bool(self.username) != bool(self.secret_file):
            raise ValueError("SMTP-Benutzer und Secret-Datei gemeinsam angeben")
        return self


class Host(Model):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,39}$")
    name: str = Field(min_length=1, max_length=80)
    networks: list[str] = Field(min_length=1, max_length=32)
    sender: str = ""
    profile: str
    enabled: bool = True

    @field_validator("networks")
    @classmethod
    def validate_networks(cls, values):
        for value in values:
            network = ipaddress.ip_network(value, strict=True)
            if network.prefixlen == 0:
                raise ValueError("Globale Freigaben /0 sind nicht erlaubt")
        return values

    @field_validator("sender")
    @classmethod
    def validate_sender(cls, value):
        return mailbox(value) if value else value


class Config(Model):
    schema_version: Literal[1] = 1
    hostname: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}$")
    default_profile: str
    profiles: list[Profile] = Field(min_length=1, max_length=50)
    hosts: list[Host] = Field(default_factory=list, max_length=1000)

    @model_validator(mode="after")
    def check_references(self):
        ids = [p.id for p in self.profiles]
        if len(ids) != len(set(ids)) or len({h.id for h in self.hosts}) != len(
            self.hosts
        ):
            raise ValueError("Kennungen müssen eindeutig sein")
        if self.default_profile not in ids or any(
            h.profile not in ids for h in self.hosts
        ):
            raise ValueError("Unbekanntes Versandprofil")
        networks = []
        for host in self.hosts:
            if not host.enabled:
                continue
            for value in host.networks:
                net = ipaddress.ip_network(value)
                if any(
                    net.version == other.version and net.overlaps(other)
                    for other in networks
                ):
                    raise ValueError("Aktive Hostnetze dürfen sich nicht überschneiden")
                networks.append(net)
        return self

    def find_host(self, address: str):
        ip = ipaddress.ip_address(address)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        for host in self.hosts:
            if host.enabled and any(
                ip in ipaddress.ip_network(n) for n in host.networks
            ):
                return host
        return None


class UniqueLoader(yaml.SafeLoader):
    pass


def unique_mapping(loader, node, deep=False):
    result = {}
    for key, value in node.value:
        key = loader.construct_object(key, deep=deep)
        if not isinstance(key, str):
            raise ValueError("YAML-Schlüssel müssen Zeichenketten sein")
        if key in result:
            raise ValueError("Doppelte YAML-Schlüssel sind nicht erlaubt")
        result[key] = loader.construct_object(value, deep=deep)
    return result


UniqueLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping
)


def load_document(text: str):
    if len(text.encode()) > 131072:
        raise ValueError("YAML darf höchstens 128 KiB groß sein")
    depth, count = 0, 0
    for token in yaml.scan(text):
        count += 1
        if isinstance(token, (yaml.AliasToken, yaml.AnchorToken)):
            raise ValueError("YAML-Anker und Aliasse werden nicht unterstützt")
        if isinstance(
            token,
            (
                yaml.BlockMappingStartToken,
                yaml.BlockSequenceStartToken,
                yaml.FlowMappingStartToken,
                yaml.FlowSequenceStartToken,
            ),
        ):
            depth += 1
        elif isinstance(
            token,
            (yaml.BlockEndToken, yaml.FlowMappingEndToken, yaml.FlowSequenceEndToken),
        ):
            depth -= 1
        if depth > 32 or count > 30000:
            raise ValueError("YAML-Struktur zu komplex")
    return yaml.load(text, Loader=UniqueLoader)  # noqa: S506  # SafeLoader-Subklasse


def parse(text: str) -> Config:
    return Config.model_validate(load_document(text))


def dump(config: Config) -> str:
    return yaml.safe_dump(config.model_dump(), sort_keys=False, allow_unicode=True)


def revision(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()
