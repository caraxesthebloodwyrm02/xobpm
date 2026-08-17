"""
Comprehensive Test Suite for xobpm stdlib async/await REST API & MCP Server
===========================================================================
"""

import asyncio
import json

import pytest

from xobpm import HttpRequest, XobpmApiServer


@pytest.mark.asyncio
async def test_api_server_routes_in_process() -> None:
    """Validates handlers in-process via direct handler calls without binding sockets."""
    server = XobpmApiServer()

    # 1. Health
    req = HttpRequest(method="GET", path="/api/health", query={}, headers={}, body=b"")
    res = await server.handle_health(req)
    assert res.status == 200
    data = json.loads(res.body.decode("utf-8"))
    assert data["status"] == "healthy"
    assert "version" in data

    # 2. Rack
    req = HttpRequest(method="GET", path="/api/rack", query={}, headers={}, body=b"")
    res = await server.handle_get_rack(req)
    assert res.status == 200
    data = json.loads(res.body.decode("utf-8"))
    assert data["count"] >= 5

    # 3. Session Gauges
    req = HttpRequest(method="GET", path="/api/session", query={}, headers={}, body=b"")
    res = await server.handle_get_session(req)
    assert res.status == 200
    data = json.loads(res.body.decode("utf-8"))
    assert data["gauges"]["health"] == 1.0
    assert data["routing"]["circuit_state"] == "CLOSED"

    # 4. Modulate Health & Space Creation
    body = json.dumps({"delta_health": -0.6, "delta_trust": -0.6, "reason": "TEST_DECAY"}).encode("utf-8")
    req = HttpRequest(method="POST", path="/api/session/health", query={}, headers={"content-type": "application/json"}, body=body)
    res = await server.handle_modulate_health(req)
    assert res.status == 200
    data = json.loads(res.body.decode("utf-8"))
    assert data["status"] == "success"
    assert data["current_session"]["circuit_state"] == "HALF_OPEN"
    assert data["current_session"]["backoff_delay_s"] > 0.05

    # 5. Recover Session
    body = json.dumps({"boost": 0.8}).encode("utf-8")
    req = HttpRequest(method="POST", path="/api/session/recover", query={}, headers={}, body=body)
    res = await server.handle_recover_session(req)
    assert res.status == 200
    data = json.loads(res.body.decode("utf-8"))
    assert data["session"]["circuit_state"] == "CLOSED"

    # 6. Resolve Chain
    body = json.dumps({"chain": "spatial:radius=5000/series_filter:lpf_cutoff=800"}).encode("utf-8")
    req = HttpRequest(method="POST", path="/api/chain/resolve", query={}, headers={}, body=body)
    res = await server.handle_resolve_chain(req)
    assert res.status == 200
    data = json.loads(res.body.decode("utf-8"))
    assert data["frame_count"] == 1
    assert data["frames"][0]["values"]["spatial"]["radius"] == 5000.0

    # 7. Governance Matrix & Classify
    mat_res = await server.handle_governance_matrix(HttpRequest("GET", "/api/governance/matrix", {}, {}, b""))
    assert mat_res.status == 200
    mat_data = json.loads(mat_res.body.decode("utf-8"))
    assert "metrics" in mat_data

    class_req = HttpRequest("POST", "/api/governance/classify", {}, {}, b'{"intent": "inspect_test"}')
    class_res = await server.handle_governance_classify(class_req)
    assert class_res.status == 200
    class_data = json.loads(class_res.body.decode("utf-8"))
    assert class_data["verdict"] == "ALLOW_SAFE"


@pytest.mark.asyncio
async def test_api_server_live_socket_roundtrip() -> None:
    """Spins up live server on ephemeral localhost port and tests HTTP client roundtrip."""
    app = XobpmApiServer()
    server = await app.start(host="127.0.0.1", port=0)
    port = server.sockets[0].getsockname()[1]

    try:
        # 1. Test GET /api/health over socket
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        await writer.drain()

        raw_response = await reader.read()
        writer.close()
        await writer.wait_closed()

        assert b"HTTP/1.1 200 OK" in raw_response
        assert b'"status": "healthy"' in raw_response

        # 2. Test POST /api/session/health over socket
        payload = b'{"delta_health": -0.85, "delta_trust": -0.85}'
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        req_bytes = (
            f"POST /api/session/health HTTP/1.1\r\n"
            f"Host: 127.0.0.1\r\n"
            f"Content-Length: {len(payload)}\r\n"
            f"Content-Type: application/json\r\n"
            f"Connection: close\r\n\r\n"
        ).encode() + payload
        writer.write(req_bytes)
        await writer.drain()

        raw_response = await reader.read()
        writer.close()
        await writer.wait_closed()

        assert b"HTTP/1.1 200 OK" in raw_response
        assert b'"circuit_state": "OPEN"' in raw_response

        # 3. Test MCP Tool list over HTTP socket
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"GET /api/mcp/tools HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        await writer.drain()

        raw_response = await reader.read()
        writer.close()
        await writer.wait_closed()

        assert b"HTTP/1.1 200 OK" in raw_response
        assert b"apparat_classify_call" in raw_response

        # 4. Test 404 Route Not Found
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"GET /api/nonexistent HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        await writer.drain()

        raw_response = await reader.read()
        writer.close()
        await writer.wait_closed()

        assert b"HTTP/1.1 404 Not Found" in raw_response

        # 5. Test OPTIONS CORS Preflight
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"OPTIONS /api/governance/pipeline HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        await writer.drain()

        raw_response = await reader.read()
        writer.close()
        await writer.wait_closed()

        assert b"HTTP/1.1 204 No Content" in raw_response
        assert b"Access-Control-Allow-Origin: *" in raw_response

    finally:
        await app.stop()


@pytest.mark.asyncio
async def test_api_server_concurrent_requests() -> None:
    """Validates that the async server handles concurrent requests without blocking."""
    app = XobpmApiServer()
    server = await app.start(host="127.0.0.1", port=0)
    port = server.sockets[0].getsockname()[1]

    async def _send_req(idx: int) -> bytes:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        await writer.drain()
        data = await reader.read()
        writer.close()
        await writer.wait_closed()
        return data

    try:
        results = await asyncio.gather(*[_send_req(i) for i in range(10)])
        assert len(results) == 10
        for r in results:
            assert b"HTTP/1.1 200 OK" in r
    finally:
        await app.stop()
