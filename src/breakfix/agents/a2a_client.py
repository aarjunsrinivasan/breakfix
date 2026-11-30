"""A2A client used by the Incident Commander to discover and delegate to remote agents."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from a2a.client import ClientConfig, create_client
from a2a.helpers import get_message_text, new_text_part
from a2a.types import Message, Role, SendMessageRequest, TaskState
from google.protobuf.json_format import MessageToDict

from breakfix.core.config import get_settings
from breakfix.core.secrets import get_secret
from breakfix.idp.auth import A2A_SCOPE, TOKEN_PATH

A2A_TIMEOUT = httpx.Timeout(900.0, connect=10.0)


class TokenProvider:
    """OAuth2 client-credentials against the IdP, cached until shortly before expiry."""

    def __init__(self, token_url: str, client_id: str, client_secret: str, scope: str) -> None:
        self.token_url, self.client_id, self.client_secret, self.scope = (
            token_url,
            client_id,
            client_secret,
            scope,
        )
        self._token: str | None = None
        self._expiry = 0.0

    async def token(self) -> str:
        if self._token and time.time() < self._expiry - 30:
            return self._token
        async with httpx.AsyncClient(timeout=10) as http:
            resp = await http.post(
                self.token_url,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "scope": self.scope,
                },
            )
        resp.raise_for_status()
        body = resp.json()
        self._token = body["access_token"]
        self._expiry = time.time() + float(body.get("expires_in", 300))
        return self._token


@dataclass
class DelegationResult:
    agent: str
    state: str
    text: str
    data: dict[str, Any] = field(default_factory=dict)
    updates: list[str] = field(default_factory=list)


class RemoteAgents:
    """Discovers remote agents (Agent Cards) and delegates tasks to them over A2A."""

    def __init__(
        self,
        urls: dict[str, str],
        tokens: TokenProvider | None = None,
        http_factory: Callable[[dict[str, str]], httpx.AsyncClient] | None = None,
    ) -> None:
        self.urls = urls
        self.tokens = tokens or TokenProvider(
            get_settings().idp_url + TOKEN_PATH,
            "incident-commander",
            get_secret("commander-client"),
            A2A_SCOPE,
        )
        self._http_factory = http_factory or (
            lambda headers: httpx.AsyncClient(timeout=A2A_TIMEOUT, headers=headers)
        )

    async def cards(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        async with self._http_factory({}) as http:
            for name, url in self.urls.items():
                try:
                    resp = await http.get(url + "/.well-known/agent-card.json", timeout=5)
                    card = resp.json()
                    out[name] = {
                        "description": card.get("description"),
                        "skills": [
                            {"id": s.get("id"), "description": s.get("description")}
                            for s in card.get("skills", [])
                        ],
                        "available": True,
                    }
                except httpx.HTTPError as exc:
                    out[name] = {"available": False, "error": str(exc)}
        return out

    async def delegate(
        self,
        agent: str,
        text: str,
        metadata: dict[str, Any],
        on_update: Callable[[str], None] | None = None,
    ) -> DelegationResult:
        if agent not in self.urls:
            raise ValueError(f"Unknown remote agent '{agent}'. Known: {sorted(self.urls)}")
        headers = {"Authorization": f"Bearer {await self.tokens.token()}"}
        result = DelegationResult(agent=agent, state="UNKNOWN", text="")
        async with self._http_factory(headers) as http:
            client = await create_client(
                self.urls[agent], client_config=ClientConfig(httpx_client=http, streaming=True)
            )
            message = Message(
                message_id=str(uuid.uuid4()),
                role=Role.ROLE_USER,
                parts=[new_text_part(text)],
                metadata=metadata,
            )
            async for resp in client.send_message(SendMessageRequest(message=message)):
                if resp.HasField("status_update"):
                    status = resp.status_update.status
                    if status.HasField("message"):
                        update = get_message_text(status.message)
                        result.updates.append(update)
                        if on_update:
                            on_update(update)
                    result.state = TaskState.Name(status.state)
                elif resp.HasField("task"):
                    task = resp.task
                    result.state = TaskState.Name(task.status.state)
                    if task.status.HasField("message"):
                        result.text = get_message_text(task.status.message) or result.text
                    self._collect_artifacts(task.artifacts, result)
                elif resp.HasField("artifact_update"):
                    self._collect_artifacts([resp.artifact_update.artifact], result)
                elif resp.HasField("message"):
                    result.text = get_message_text(resp.message)
        return result

    @staticmethod
    def _collect_artifacts(artifacts: Any, result: DelegationResult) -> None:
        for artifact in artifacts:
            for part in artifact.parts:
                if part.HasField("text") and part.text:
                    result.text = part.text
                elif part.HasField("data"):
                    data = MessageToDict(part.data)
                    if isinstance(data, dict):
                        result.data.update(data)
