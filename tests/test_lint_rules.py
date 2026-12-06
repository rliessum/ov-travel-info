"""Tests proving custom Pylint AST rules catch real defect classes."""
from __future__ import annotations

import astroid
from pylint.testutils import CheckerTestCase, MessageTest

from pylint_ret_ns import RETNSIntegrationChecker

_MOD = "custom_components.ret_ns_departures.sample"


class TestRETNSIntegrationChecker(CheckerTestCase):
    """Verify every custom AST lint rule fires on bad code and passes valid code."""

    CHECKER_CLASS = RETNSIntegrationChecker

    def test_sync_beautifulsoup_in_coroutine_fails(self) -> None:
        """R9001 catches synchronous BeautifulSoup() directly inside async def."""
        node = astroid.parse(
            """
            from bs4 import BeautifulSoup

            async def async_fetch(html: str):
                return BeautifulSoup(html, "html.parser")
            """,
            module_name=_MOD,
        )
        call_node = node.body[1].body[0].value
        with self.assertAddsMessages(
            MessageTest(
                msg_id="sync-html-parse-in-coroutine",
                node=call_node,
                args=("async_fetch",),
            ),
            ignore_position=True,
        ):
            self.walk(node)

    def test_offloaded_or_sync_beautifulsoup_passes(self) -> None:
        """R9001 allows asyncio.to_thread(BeautifulSoup, ...) and sync helpers."""
        node = astroid.parse(
            """
            import asyncio
            from bs4 import BeautifulSoup

            async def async_parse(html: str):
                return await asyncio.to_thread(BeautifulSoup, html, "html.parser")

            def parse_sync(html: str):
                return BeautifulSoup(html, "html.parser")
            """,
            module_name=_MOD,
        )
        with self.assertNoMessages():
            self.walk(node)

    def test_blocking_http_imports_fail(self) -> None:
        """R9002 rejects requests, httpx, and urllib.request inside integration modules."""
        node = astroid.parse(
            """
            import requests
            from urllib import request
            """,
            module_name=_MOD,
        )
        with self.assertAddsMessages(
            MessageTest(
                msg_id="blocking-http-import",
                node=node.body[0],
                args=("requests",),
            ),
            MessageTest(
                msg_id="blocking-http-import",
                node=node.body[1],
                args=("urllib.request",),
            ),
            ignore_position=True,
        ):
            self.walk(node)

    def test_unbounded_session_call_fails_and_bounded_passes(self) -> None:
        """R9003 rejects session.get() outside asyncio.timeout() and allows bounded calls."""
        bad = astroid.parse(
            """
            async def fetch(self, url: str):
                async with self._session.get(url) as resp:
                    return await resp.text()
            """,
            module_name=_MOD,
        )
        call_node = bad.body[0].body[0].items[0][0]
        with self.assertAddsMessages(
            MessageTest(
                msg_id="unbounded-http-call",
                node=call_node,
                args=("self._session.get",),
            ),
            ignore_position=True,
        ):
            self.walk(bad)

        good = astroid.parse(
            """
            import asyncio

            async def fetch(self, url: str):
                async with asyncio.timeout(10):
                    async with self._session.get(url) as resp:
                        return await resp.text()
            """,
            module_name=_MOD,
        )
        with self.assertNoMessages():
            self.walk(good)

    def test_entity_missing_contracts_fails(self) -> None:
        """R9004 catches concrete HA entity classes missing _attr_has_entity_name or _attr_translation_key."""
        bad = astroid.parse(
            """
            class BadSensor(SensorEntity):
                pass
            """,
            module_name=_MOD,
        )
        cls_node = bad.body[0]
        with self.assertAddsMessages(
            MessageTest(
                msg_id="entity-contract-violation",
                node=cls_node,
                args=("BadSensor", "missing '_attr_has_entity_name = True'"),
            ),
            MessageTest(
                msg_id="entity-contract-violation",
                node=cls_node,
                args=("BadSensor", "missing non-empty '_attr_translation_key'"),
            ),
            ignore_position=True,
        ):
            self.walk(bad)

    def test_naive_datetime_calls_fail_and_tz_aware_pass(self) -> None:
        """R9005 rejects naive datetime calls and ambiguous dt_util.as_utc()."""
        bad = astroid.parse(
            """
            from datetime import datetime
            import homeassistant.util.dt as dt_util

            def stamp(ts, dt):
                return (
                    datetime.now(),
                    datetime.utcnow(),
                    datetime.fromtimestamp(ts),
                    dt_util.as_utc(dt),
                )
            """,
            module_name=_MOD,
        )
        ret_elts = bad.body[2].body[0].value.elts
        with self.assertAddsMessages(
            MessageTest(
                msg_id="naive-datetime-call",
                node=ret_elts[0],
                args=("datetime.now",),
            ),
            MessageTest(
                msg_id="naive-datetime-call",
                node=ret_elts[1],
                args=("datetime.utcnow",),
            ),
            MessageTest(
                msg_id="naive-datetime-call",
                node=ret_elts[2],
                args=("datetime.fromtimestamp",),
            ),
            MessageTest(
                msg_id="naive-datetime-call",
                node=ret_elts[3],
                args=("dt_util.as_utc",),
            ),
            ignore_position=True,
        ):
            self.walk(bad)

        good = astroid.parse(
            """
            from datetime import datetime, timezone

            def stamp(ts, tz):
                return (
                    datetime.now(tz),
                    datetime.now(timezone.utc),
                    datetime.fromtimestamp(ts, tz=timezone.utc),
                    datetime.fromtimestamp(ts, tz),
                )
            """,
            module_name=_MOD,
        )
        with self.assertNoMessages():
            self.walk(good)

    def test_dynamic_name_without_pinned_entity_id_fails(self) -> None:
        """R9006 catches entities overriding name without pinning self.entity_id."""
        bad = astroid.parse(
            """
            class LeakySensor(SensorEntity):
                _attr_has_entity_name = True
                _attr_translation_key = "next_departure"

                @property
                def name(self):
                    return "Line 1 to Holy"
            """,
            module_name=_MOD,
        )
        cls_node = bad.body[0]
        with self.assertAddsMessages(
            MessageTest(
                msg_id="unpinned-dynamic-entity-name",
                node=cls_node,
                args=("LeakySensor",),
            ),
            ignore_position=True,
        ):
            self.walk(bad)

        good = astroid.parse(
            """
            class PinnedSensor(SensorEntity):
                _attr_has_entity_name = True
                _attr_translation_key = "next_departure"

                def __init__(self):
                    self.entity_id = "sensor.ret_beurs_next_departure"

                @property
                def name(self):
                    return "Line 1 to Holy"
            """,
            module_name=_MOD,
        )
        with self.assertNoMessages():
            self.walk(good)

    def test_authenticated_http_call_requires_allow_redirects_false(self) -> None:
        """R9007 catches aiohttp calls sending headers without allow_redirects=False."""
        bad = astroid.parse(
            """
            import asyncio

            async def fetch(self, url: str):
                async with asyncio.timeout(10):
                    async with self._session.get(url, headers=self._headers()) as resp:
                        return await resp.json()
            """,
            module_name=_MOD,
        )
        call_node = bad.body[1].body[0].body[0].items[0][0]
        with self.assertAddsMessages(
            MessageTest(
                msg_id="authenticated-http-redirects",
                node=call_node,
                args=("self._session.get",),
            ),
            ignore_position=True,
        ):
            self.walk(bad)

        good = astroid.parse(
            """
            import asyncio

            async def fetch(self, url: str):
                async with asyncio.timeout(10):
                    async with self._session.get(
                        url, headers=self._headers(), allow_redirects=False
                    ) as resp:
                        return await resp.json()
            """,
            module_name=_MOD,
        )
        with self.assertNoMessages():
            self.walk(good)
