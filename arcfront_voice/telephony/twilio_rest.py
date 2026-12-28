"""Twilio REST actions used during a live call (warm handoff to a staff line)."""

from __future__ import annotations

from typing import Optional
from xml.sax.saxutils import escape

import httpx

API = "https://api.twilio.com/2010-04-01"


class TwilioTelephony:
    def __init__(self, account_sid: str, auth_token: str,
                 client: Optional[httpx.AsyncClient] = None) -> None:
        if not account_sid or not auth_token:
            raise RuntimeError("TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN are required for transfers")
        self.account_sid = account_sid
        self.auth_token = auth_token
        self._client = client or httpx.AsyncClient(timeout=10.0)

    async def transfer(self, call_sid: str, number: str) -> None:
        """Redirect a live call to a staff number. This ends the media stream."""
        twiml = f"<Response><Dial>{escape(number)}</Dial></Response>"
        resp = await self._client.post(
            f"{API}/Accounts/{self.account_sid}/Calls/{call_sid}.json",
            data={"Twiml": twiml},
            auth=(self.account_sid, self.auth_token),
        )
        resp.raise_for_status()
