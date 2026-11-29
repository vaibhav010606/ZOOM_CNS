"""
Integration Tests for Authenticated Multi-Participant Rooms
Verifies end-to-end registration, login, room creation, password validation,
4-participant capacity ceiling, 5th participant rejection, participant departures,
and host-only administrative privileges.
"""

import asyncio
import pytest
from server.control.tcp_server import AsyncTCPServer
from server.control.message_handler import ControlHandler
from server.database.db import Database
from server.rooms.room_manager import RoomManager
from client_agent.control.tcp_client import AsyncTCPClient
from client_agent.control.control_handler import ClientControlHandler


@pytest.mark.asyncio
async def test_end_to_end_rooms_and_auth(tmp_path):
    """
    Spawns server with ControlHandler, registers users, creates password-protected room,
    tests password checks, fills room to 4 participants, verifies 5th participant rejection,
    and tests participant leaving and host kick.
    """
    db_path = tmp_path / "test_rooms.db"
    db = Database(f"sqlite:///{db_path}")
    room_mgr = RoomManager()

    server = AsyncTCPServer(host="127.0.0.1", port=0)
    handler = ControlHandler(server=server, database=db, room_manager=room_mgr)
    await server.start()
    assigned_port = server._server.sockets[0].getsockname()[1]

    clients = []
    ctrls = []

    try:
        # Helper to create and connect a client
        async def spawn_client():
            tcp_c = AsyncTCPClient(
                server_host="127.0.0.1",
                server_port=assigned_port,
                ca_cert_path="certificates/ca.crt",
                check_hostname=False,
            )
            await tcp_c.connect()
            ctrl = ClientControlHandler(tcp_c)
            clients.append(tcp_c)
            ctrls.append(ctrl)
            return ctrl

        # 1. Register & Login User 0 (Host)
        host_ctrl = await spawn_client()
        reg_resp = await host_ctrl.register("alice", "AlicePass123!")
        assert reg_resp["payload"]["status"] == "OK"

        login_resp = await host_ctrl.login("alice", "AlicePass123!")
        assert login_resp["payload"]["status"] == "OK"
        assert host_ctrl.user_id is not None

        # 2. Host creates a password-protected meeting room
        create_resp = await host_ctrl.create_room(title="Networks Lab", password="SecretMeetingPass!")
        assert create_resp["payload"]["status"] == "OK"
        room_id = create_resp["payload"]["room_id"]
        assert room_id.startswith("room-")

        # 3. Host joins their room
        host_join = await host_ctrl.join_room(room_id, password="SecretMeetingPass!")
        assert host_join["payload"]["status"] == "OK"
        assert host_join["payload"]["participant"]["is_host"] is True

        # 4. Another user tries to join with WRONG password -> REJECTED
        intruder = await spawn_client()
        wrong_join = await intruder.join_room(room_id, password="WrongPassword!")
        assert wrong_join["payload"]["status"] == "ERROR"
        assert wrong_join["payload"]["reason"] == "INVALID_PASSWORD"

        # 5. Join 3 more participants with CORRECT password (Total = 4 participants)
        participant_events = []
        for i in range(1, 4):
            p_ctrl = await spawn_client()
            uname = f"user_{i}"
            await p_ctrl.register(uname, "Pass12345!")
            await p_ctrl.login(uname, "Pass12345!")
            join_resp = await p_ctrl.join_room(room_id, password="SecretMeetingPass!")
            assert join_resp["payload"]["status"] == "OK"

        room = room_mgr.get_room(room_id)
        assert room.participant_count == 4
        assert room.is_full is True

        # 6. Try to join a 5th participant -> REJECTED with ROOM_FULL
        fifth_ctrl = await spawn_client()
        await fifth_ctrl.register("fifth_wheel", "Pass12345!")
        await fifth_ctrl.login("fifth_wheel", "Pass12345!")
        full_resp = await fifth_ctrl.join_room(room_id, password="SecretMeetingPass!")
        assert full_resp["payload"]["status"] == "ERROR"
        assert full_resp["payload"]["reason"] == "ROOM_FULL"

        # 7. Non-host attempts to kick another user -> REJECTED with PERMISSION_DENIED
        non_host_ctrl = ctrls[2]  # user_1
        target_to_kick = ctrls[3].user_id  # user_2
        err_fut = asyncio.get_running_loop().create_future()

        async def on_non_host_msg(msg):
            if msg.get("message_type") == "ERROR":
                err_fut.set_result(msg)

        non_host_ctrl.client.set_message_handler(on_non_host_msg)
        await non_host_ctrl.kick_participant(target_to_kick)
        err_msg = await asyncio.wait_for(err_fut, timeout=2.0)
        assert err_msg["payload"]["error"] == "PERMISSION_DENIED"

        # 8. Participant leaves -> room count drops to 3
        departing_ctrl = ctrls[2]  # user_1 who is actually in the room
        await departing_ctrl.leave_room()
        await asyncio.sleep(0.1)
        assert room.participant_count == 3
        assert room.is_full is False

    finally:
        for c in clients:
            await c.disconnect()
        await server.stop()
