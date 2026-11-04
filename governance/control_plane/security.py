"""Autenticação server-side do control plane (local, para testes e demonstração).

O contexto de autenticação (``AuthContext``) só é criado por ``Authenticator.issue*`` a partir do
registro de identidades do servidor e é assinado com HMAC-SHA256. Toda autorização revalida a
assinatura **e** compara papéis/times com o registro: papéis passados por um cliente, por um
LLM ou por um contexto adulterado são rejeitados.

Agentes: ``issue_agent(agent_id, on_behalf_of=<humano>)`` produz um contexto cujas permissões
efetivas são a **interseção** entre o papel do agente e as permissões do humano; um agente nunca
possui privilégio próprio acima do humano que representa.

Limite: isto não é um IdP. Em produção, o ``AuthContext`` deve vir de OIDC/SAML validado no
servidor (Unity Catalog/Databricks herda do token do usuário); aqui o registro YAML faz esse papel.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml

from .domain import Principal

FIXTURES = Path(__file__).parent / "fixtures"


class AuthError(Exception):
    pass


@dataclass(frozen=True)
class AuthContext:
    principal_id: str
    kind: str
    roles: tuple[str, ...]
    teams: tuple[str, ...]
    on_behalf_of: str | None
    sig: str

    def with_roles(self, roles: tuple[str, ...]) -> "AuthContext":
        """Só para testes de adulteração: altera papéis SEM reassinar."""
        return replace(self, roles=roles)


def _payload(principal_id: str, kind: str, roles: tuple[str, ...], teams: tuple[str, ...],
             on_behalf_of: str | None) -> bytes:
    return json.dumps([principal_id, kind, sorted(roles), sorted(teams), on_behalf_of],
                      separators=(",", ":")).encode("utf-8")


class Authenticator:
    def __init__(self, identities: dict[str, dict[str, Any]], signing_key: bytes | None = None) -> None:
        self._identities = identities
        env_key = os.environ.get("ARGUS_GOV_SIGNING_KEY")
        self._key = signing_key or (env_key.encode() if env_key else secrets.token_bytes(32))

    @classmethod
    def from_yaml(cls, path: Path | str | None = None, signing_key: bytes | None = None) -> "Authenticator":
        data = yaml.safe_load(Path(path or FIXTURES / "identities.yaml").read_text(encoding="utf-8"))
        return cls({i["id"]: i for i in data["identities"]}, signing_key)

    def known(self, principal_id: str) -> dict[str, Any] | None:
        return self._identities.get(principal_id)

    def _sign(self, principal_id: str, kind: str, roles: tuple[str, ...], teams: tuple[str, ...],
              on_behalf_of: str | None) -> str:
        return hmac.new(self._key, _payload(principal_id, kind, roles, teams, on_behalf_of),
                        hashlib.sha256).hexdigest()

    def issue(self, principal_id: str) -> AuthContext:
        ident = self._identities.get(principal_id)
        if ident is None:
            raise AuthError(f"identidade desconhecida: {principal_id}")
        if ident["kind"] != "human":
            raise AuthError("agentes devem usar issue_agent(on_behalf_of=...)")
        roles, teams = tuple(ident["roles"]), tuple(ident.get("teams", []))
        return AuthContext(principal_id, "human", roles, teams, None,
                           self._sign(principal_id, "human", roles, teams, None))

    def issue_agent(self, agent_id: str, on_behalf_of: str) -> AuthContext:
        agent, human = self._identities.get(agent_id), self._identities.get(on_behalf_of)
        if agent is None or agent["kind"] != "agent":
            raise AuthError(f"agente desconhecido: {agent_id}")
        if human is None or human["kind"] != "human":
            raise AuthError("um agente só atua em nome de um humano autenticado")
        roles, teams = tuple(agent["roles"]), ()
        return AuthContext(agent_id, "agent", roles, teams, on_behalf_of,
                           self._sign(agent_id, "agent", roles, teams, on_behalf_of))

    def verify(self, ctx: AuthContext) -> Principal:
        """Valida assinatura e consistência com o registro do servidor."""
        expected = self._sign(ctx.principal_id, ctx.kind, ctx.roles, ctx.teams, ctx.on_behalf_of)
        if not hmac.compare_digest(expected, ctx.sig):
            raise AuthError("contexto de autenticação adulterado (assinatura inválida)")
        ident = self._identities.get(ctx.principal_id)
        if ident is None or ident["kind"] != ctx.kind or tuple(ident["roles"]) != ctx.roles:
            raise AuthError("contexto diverge do registro de identidades do servidor")
        return Principal(ctx.principal_id, ctx.kind, ctx.roles, ctx.teams, ctx.on_behalf_of)

    def principal_of(self, principal_id: str) -> Principal:
        """Principal humano por id (usado só para a interseção agente x humano)."""
        ident = self._identities.get(principal_id)
        if ident is None:
            raise AuthError(f"identidade desconhecida: {principal_id}")
        return Principal(principal_id, ident["kind"], tuple(ident["roles"]),
                         tuple(ident.get("teams", [])))
