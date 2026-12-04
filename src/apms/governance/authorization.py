"""Single-use HMAC-SHA256 AuthorizationToken issuance engine (Deliverable D2.7)."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import insert
from sqlalchemy.orm import Session

from apms.config import get_settings
from apms.db.models import AuthorizationRow
from apms.governance.schemas import (
    AuthorizationToken,
    ProofCarryingTrade,
    compute_authorization_hmac,
    verify_authorization_hmac,
)

_INSERT_AUTH_STMT = insert(AuthorizationRow)


class AuthorizationError(PermissionError):
    """Raised when AuthorizationToken issuance preconditions are violated."""


class AuthorizationEngine:
    """Governance-exclusive issuer of single-use HMAC-SHA256 execution capabilities."""

    def __init__(self, *, hmac_secret: str | None = None) -> None:
        self._hmac_secret = hmac_secret

    def _resolve_secret(self) -> str:
        if self._hmac_secret is not None:
            return self._hmac_secret
        return get_settings().apms_auth_hmac_secret.get_secret_value()

    def build_token(
        self,
        *,
        pct: ProofCarryingTrade,
        expires_at_session: int,
        token_id: UUID | None = None,
    ) -> AuthorizationToken:
        """Validate PCT preconditions and sign an in-memory single-use AuthorizationToken."""
        if pct.compliance_status != "APPROVED":
            raise AuthorizationError(
                f"Cannot issue AuthorizationToken for PCT {pct.pct_id} with status={pct.compliance_status!r}."
            )
        if not pct.verify_payload_sha256():
            raise AuthorizationError(f"Cannot issue AuthorizationToken for tampered PCT {pct.pct_id}.")
        if expires_at_session < 0:
            raise AuthorizationError(f"expires_at_session cannot be negative, got {expires_at_session}.")

        resolved_token_id = uuid4() if token_id is None else token_id
        secret = self._resolve_secret()
        sig = compute_authorization_hmac(
            secret=secret,
            token_id=resolved_token_id,
            pct_id=pct.pct_id,
            payload_sha256=pct.payload_sha256,
            trade_id=pct.trade_id,
            client_id=pct.client_id,
            portfolio_version=pct.portfolio_version,
            mandate_version=pct.mandate_version,
            market_snapshot_id=pct.market_snapshot_id,
            expires_at_session=expires_at_session,
        )
        return AuthorizationToken(
            token_id=resolved_token_id,
            pct_id=pct.pct_id,
            payload_sha256=pct.payload_sha256,
            trade_id=pct.trade_id,
            client_id=pct.client_id,
            portfolio_version=pct.portfolio_version,
            mandate_version=pct.mandate_version,
            market_snapshot_id=pct.market_snapshot_id,
            expires_at_session=expires_at_session,
            hmac_signature=sig,
            consumed_at=None,
        )

    def persist_token(self, session: Session, token: AuthorizationToken, *, flush: bool = True) -> None:
        """Persist an already-signed AuthorizationToken to authorization_tokens."""
        session.connection().execute(
            _INSERT_AUTH_STMT,
            {
                "token_id": token.token_id,
                "pct_id": token.pct_id,
                "trade_id": token.trade_id,
                "client_id": token.client_id,
                "portfolio_version": token.portfolio_version,
                "mandate_version": token.mandate_version,
                "market_snapshot_id": token.market_snapshot_id,
                "payload_sha256": token.payload_sha256,
                "hmac_signature": token.hmac_signature,
                "expires_at_session": token.expires_at_session,
                "consumed_at": token.consumed_at,
            },
        )
        _ = flush

    def issue_token(
        self,
        session: Session,
        *,
        pct: ProofCarryingTrade,
        expires_at_session: int,
        token_id: UUID | None = None,
    ) -> AuthorizationToken:
        """Issue and persist an unconsumed single-use AuthorizationToken for an APPROVED PCT."""
        token = self.build_token(pct=pct, expires_at_session=expires_at_session, token_id=token_id)
        self.persist_token(session, token, flush=True)
        return token

    def verify_signature(self, token: AuthorizationToken) -> bool:
        """Verify HMAC signature against the Governance-boundary signing secret."""
        return verify_authorization_hmac(token, self._resolve_secret())


__all__ = [
    "AuthorizationEngine",
    "AuthorizationError",
]
