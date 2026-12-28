"""Short-lived LiveKit room tokens for the browser client.

The API secret stays on the server. The browser only ever receives a token that can join one room
and expires. Run locally to get a token for manual testing:

    LIVEKIT_API_KEY=... LIVEKIT_API_SECRET=... python -m arcfront_voice.livekit_agent.tokens --room demo-1
"""

from __future__ import annotations

import argparse
import os
import uuid
from datetime import timedelta

from livekit import api


def make_token(api_key: str, api_secret: str, room: str, identity: str, ttl_minutes: int = 30) -> str:
    grants = api.VideoGrants(room_join=True, room=room, can_publish=True,
                             can_subscribe=True, can_publish_data=True)
    return (api.AccessToken(api_key, api_secret)
            .with_identity(identity)
            .with_name(identity)
            .with_grants(grants)
            .with_ttl(timedelta(minutes=ttl_minutes))
            .to_jwt())


def new_room_and_identity() -> tuple[str, str]:
    return f"demo-{uuid.uuid4().hex[:10]}", f"guest-{uuid.uuid4().hex[:6]}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--room", default=None, help="room name (default: a new random room)")
    parser.add_argument("--identity", default=None)
    parser.add_argument("--minutes", type=int, default=30)
    args = parser.parse_args()
    room, identity = new_room_and_identity()
    room = args.room or room
    identity = args.identity or identity
    token = make_token(os.environ["LIVEKIT_API_KEY"], os.environ["LIVEKIT_API_SECRET"], room,
                       identity, args.minutes)
    print(f"room: {room}\nidentity: {identity}\nurl: {os.environ.get('LIVEKIT_URL', '')}\ntoken: {token}")


if __name__ == "__main__":
    main()
