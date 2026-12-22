"""Offline tests for error handling, timeouts and session lifecycle."""

import asyncio
import traceback
from collections.abc import AsyncIterator, Awaitable, Callable

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web

from pyclicky import (
    AuthenticationError,
    ClickyAPIError,
    ClickyClient,
    ConnectionError,
    InvalidEndpoint,
    ServiceUnavailable,
)

SITEKEY = "s3cr3t/key+value"

OK_PAYLOAD = [
    {
        "type": "visitors",
        "dates": [{"date": "2026-08-04", "items": [{"value": "5"}]}],
    }
]

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]
Serve = Callable[[Handler], Awaitable[None]]


@pytest_asyncio.fixture
async def serve(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Serve]:
    """Start a local HTTP server and point ClickyClient at it."""

    runners: list[web.AppRunner] = []

    async def _serve(handler: Handler) -> None:
        app = web.Application()
        app.router.add_get("/api", handler)
        runner = web.AppRunner(app, shutdown_timeout=0.1)
        await runner.setup()
        runners.append(runner)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        monkeypatch.setattr(ClickyClient, "BASE_URL", f"http://127.0.0.1:{port}/api")

    yield _serve

    for runner in runners:
        await runner.cleanup()


def _json(payload: object) -> Handler:
    async def handler(request: web.Request) -> web.StreamResponse:
        return web.json_response(payload)

    return handler


def _status(status: int) -> Handler:
    async def handler(request: web.Request) -> web.StreamResponse:
        return web.Response(status=status, text="boom")

    return handler


def _assert_no_sitekey(exc: BaseException) -> None:
    """The sitekey must not appear anywhere in what a caller would log."""

    rendered = "".join(traceback.format_exception(exc)) + repr(exc)
    assert SITEKEY not in rendered
    assert "s3cr3t" not in rendered


async def test_ok(serve: Serve) -> None:
    await serve(_json(OK_PAYLOAD))
    async with ClickyClient(1, SITEKEY) as client:
        assert (await client.visitors()).value == 5


@pytest.mark.parametrize("status", [400, 401, 403, 429, 500, 502])
async def test_http_error_is_wrapped_and_redacted(serve: Serve, status: int) -> None:
    await serve(_status(status))
    async with ClickyClient(1, SITEKEY) as client:
        with pytest.raises(ClickyAPIError) as info:
            await client.visitors()
    assert str(status) in str(info.value)
    _assert_no_sitekey(info.value)


async def test_http_503_and_404(serve: Serve) -> None:
    await serve(_status(503))
    async with ClickyClient(1, SITEKEY) as client:
        with pytest.raises(ServiceUnavailable):
            await client.visitors()

    await serve(_status(404))
    async with ClickyClient(1, SITEKEY) as client:
        with pytest.raises(InvalidEndpoint):
            await client.visitors()


async def test_non_json_body(serve: Serve) -> None:
    async def handler(request: web.Request) -> web.StreamResponse:
        return web.Response(text="<html>maintenance</html>")

    await serve(handler)
    async with ClickyClient(1, SITEKEY) as client:
        with pytest.raises(ClickyAPIError) as info:
            await client.visitors()
    _assert_no_sitekey(info.value)


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"type": "visitors"},
        [{"dates": []}],
        [{"type": "visitors", "dates": [{"items": []}]}],
        [{"type": "visitors", "dates": [{"date": "not-a-date", "items": []}]}],
        [{"type": "visitors", "dates": [{"date": "2026-08-04", "items": ["x"]}]}],
        [
            {
                "type": "pages",
                "dates": [{"date": "2026-08-04", "items": [{"value_percent": "abc"}]}],
            }
        ],
    ],
)
async def test_malformed_payload(serve: Serve, payload: object) -> None:
    await serve(_json(payload))
    async with ClickyClient(1, SITEKEY) as client:
        with pytest.raises(ClickyAPIError):
            await client.visitors()


async def test_empty_value_percent_is_none(serve: Serve) -> None:
    await serve(
        _json(
            [
                {
                    "type": "pages",
                    "dates": [
                        {
                            "date": "2026-08-04",
                            "items": [{"value": "5", "value_percent": ""}],
                        }
                    ],
                }
            ]
        )
    )
    async with ClickyClient(1, SITEKEY) as client:
        report = await client.pages()
    assert report.items[0].value_percent is None


async def test_api_errors(serve: Serve) -> None:
    await serve(_json([{"error": "Invalid sitekey."}]))
    async with ClickyClient(1, SITEKEY) as client:
        with pytest.raises(AuthenticationError):
            await client.visitors()

    await serve(_json([{"error": "Something else."}]))
    async with ClickyClient(1, SITEKEY) as client:
        with pytest.raises(ClickyAPIError, match="Something else"):
            await client.visitors()


async def test_connection_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ClickyClient, "BASE_URL", "http://127.0.0.1:1/api")
    async with ClickyClient(1, SITEKEY) as client:
        with pytest.raises(ConnectionError) as info:
            await client.visitors()
    _assert_no_sitekey(info.value)


async def test_server_disconnect(serve: Serve) -> None:
    async def handler(request: web.Request) -> web.StreamResponse:
        assert request.transport is not None
        request.transport.close()
        return web.Response()

    await serve(handler)
    async with ClickyClient(1, SITEKEY) as client:
        with pytest.raises(ConnectionError) as info:
            await client.visitors()
    _assert_no_sitekey(info.value)


async def _slow(request: web.Request) -> web.StreamResponse:
    await asyncio.sleep(5)
    return web.json_response(OK_PAYLOAD)


async def test_timeout_internal_session(serve: Serve) -> None:
    await serve(_slow)
    async with ClickyClient(1, SITEKEY, timeout=0.2) as client:
        with pytest.raises(ConnectionError, match="timed out") as info:
            await asyncio.wait_for(client.visitors(), 3)
    _assert_no_sitekey(info.value)


async def test_timeout_external_session(serve: Serve) -> None:
    await serve(_slow)
    async with aiohttp.ClientSession() as session:
        client = ClickyClient(1, SITEKEY, session=session, timeout=0.2)
        with pytest.raises(ConnectionError, match="timed out"):
            await asyncio.wait_for(client.visitors(), 3)


async def test_outer_timeout_still_propagates(serve: Serve) -> None:
    """A caller's own asyncio.timeout must surface as TimeoutError."""

    await serve(_slow)
    async with ClickyClient(1, SITEKEY, timeout=30) as client:
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.2):
                await client.visitors()


async def test_reenter_internal_session(serve: Serve) -> None:
    await serve(_json(OK_PAYLOAD))
    client = ClickyClient(1, SITEKEY)
    for _ in range(3):
        async with client:
            assert (await client.visitors()).value == 5
    with pytest.raises(RuntimeError):
        _ = client.session


async def test_external_session_left_open(serve: Serve) -> None:
    await serve(_json(OK_PAYLOAD))
    async with aiohttp.ClientSession() as session:
        client = ClickyClient(1, SITEKEY, session=session)
        for _ in range(2):
            async with client:
                assert (await client.visitors()).value == 5
        assert not session.closed


def _tally(report_type: str, value: str) -> dict[str, object]:
    return {
        "type": report_type,
        "dates": [{"date": "2026-08-04", "items": [{"value": value}]}],
    }


async def test_query_many(serve: Serve) -> None:
    seen: list[str] = []

    async def handler(request: web.Request) -> web.StreamResponse:
        seen.append(request.query["type"])
        assert request.query["date"] == "today"
        return web.json_response(
            [
                _tally("visitors", "144"),
                _tally("bounce-rate", "97"),
                _tally("time-total", "1728"),
            ]
        )

    await serve(handler)
    async with ClickyClient(1, SITEKEY) as client:
        reports = await client.query_many(
            ["visitors", "bounce-rate", "visitors", "time-total"], date="today"
        )

    assert seen == ["visitors,bounce-rate,time-total"]
    assert list(reports) == ["visitors", "bounce-rate", "time-total"]
    assert reports["visitors"].value == 144
    assert reports["bounce-rate"].value == 97
    assert reports["time-total"].value == 1728


async def test_query_many_accepts_any_iterable(serve: Serve) -> None:
    await serve(_json([_tally("visitors", "1"), _tally("actions", "2")]))
    async with ClickyClient(1, SITEKEY) as client:
        reports = await client.query_many(t for t in ("visitors", "actions"))
    assert {k: r.value for k, r in reports.items()} == {"visitors": 1, "actions": 2}


async def test_query_many_missing_type(serve: Serve) -> None:
    await serve(_json([_tally("visitors", "1")]))
    async with ClickyClient(1, SITEKEY) as client:
        with pytest.raises(ClickyAPIError, match="actions"):
            await client.query_many(["visitors", "actions"])


@pytest.mark.parametrize(
    "payload",
    [
        [{"error": "Invalid sitekey."}],
        [_tally("visitors", "1"), {"error": "Invalid sitekey."}],
    ],
)
async def test_query_many_auth_error(serve: Serve, payload: object) -> None:
    await serve(_json(payload))
    async with ClickyClient(1, SITEKEY) as client:
        with pytest.raises(AuthenticationError):
            await client.query_many(["visitors", "actions"])


async def test_query_error_in_later_element(serve: Serve) -> None:
    await serve(_json([_tally("visitors", "1"), {"error": "Something else."}]))
    async with ClickyClient(1, SITEKEY) as client:
        with pytest.raises(ClickyAPIError, match="Something else"):
            await client.query("visitors,actions")


async def test_query_many_malformed_element(serve: Serve) -> None:
    await serve(_json([_tally("visitors", "1"), "oops"]))
    async with ClickyClient(1, SITEKEY) as client:
        with pytest.raises(ClickyAPIError):
            await client.query_many(["visitors", "actions"])


@pytest.mark.parametrize(
    ("types", "error"),
    [
        ([], ValueError),
        ([""], ValueError),
        (["visitors,actions"], ValueError),
        ([" visitors"], ValueError),
        ("visitors", TypeError),
    ],
)
async def test_query_many_rejects_bad_types(
    types: list[str] | str, error: type[Exception]
) -> None:
    client = ClickyClient(1, SITEKEY)
    with pytest.raises(error):
        await client.query_many(types)


@pytest.mark.parametrize(
    ("method", "report_type"),
    [
        ("visitors_unique", "visitors-unique"),
        ("visitors_new", "visitors-new"),
        ("actions_pageviews", "actions-pageviews"),
        ("actions_downloads", "actions-downloads"),
        ("actions_outbounds", "actions-outbounds"),
        ("actions_clicks", "actions-clicks"),
        ("actions_average", "actions-average"),
        ("time_average", "time-average"),
        ("time_total", "time-total"),
        ("bounce_rate", "bounce-rate"),
        ("visitors_online", "visitors-online"),
    ],
)
async def test_convenience_methods(serve: Serve, method: str, report_type: str) -> None:
    async def handler(request: web.Request) -> web.StreamResponse:
        return web.json_response([_tally(request.query["type"], "3")])

    await serve(handler)
    async with ClickyClient(1, SITEKEY) as client:
        report = await getattr(client, method)()
    assert report.type == report_type
    assert report.value == 3
