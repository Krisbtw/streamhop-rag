"""Live integration test verifying PathwayClient against the running Pathway indexer."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from uuid import uuid4

import pytest

from app.config import get_settings
from app.services.pathway_client import PathwayClient


@pytest.mark.asyncio
async def test_live_file_drop_and_delete_reflected_within_5s() -> None:
    settings = get_settings()
    docs_dir = Path(settings.live_docs_dir)
    assert docs_dir.exists(), f"live_docs_dir missing: {docs_dir}"

    token = f"STREAMHOP-PYTEST-{uuid4().hex[:10].upper()}"
    temp_file = docs_dir / f"_pytest_live_{uuid4().hex[:8]}.md"

    async with PathwayClient(settings.pathway_url, timeout_seconds=10.0) as client:
        assert await client.health_check() is True
        stats_before = await client.get_statistics()
        version_before = await client.get_index_version()
        assert version_before == stats_before.index_version

        try:
            temp_file.write_text(
                f"# Live Integration Probe\n\n"
                f"Unique marker token: `{token}`.\n"
                f"Service `chronos-probe` listens on port `9955` for Team Borealis.\n",
                encoding="utf-8",
            )

            # Poll until the dropped file is retrievable (must succeed in < 5s).
            drop_start = time.monotonic()
            found_chunk = None
            while time.monotonic() - drop_start < 5.0:
                chunks = await client.retrieve(
                    f"What port does chronos-probe use? {token}",
                    k=4,
                )
                for chunk in chunks:
                    if token in chunk.text:
                        found_chunk = chunk
                        break
                if found_chunk is not None:
                    break
                await asyncio.sleep(0.4)

            assert found_chunk is not None, (
                f"Dropped file with token {token} not retrievable within 5s"
            )
            assert found_chunk.filename == temp_file.name
            assert found_chunk.rrf_score == round(-found_chunk.raw_dist, 8)
            assert found_chunk.rrf_score > 0.0

            stats_after_add = await client.get_statistics()
            assert stats_after_add.file_count == stats_before.file_count + 1
            assert stats_after_add.index_version != version_before
        finally:
            if temp_file.exists():
                temp_file.unlink()

        # Poll until deletion propagates (must succeed in < 5s).
        del_start = time.monotonic()
        still_present = True
        while time.monotonic() - del_start < 5.0:
            chunks = await client.retrieve(token, k=4)
            still_present = any(token in chunk.text for chunk in chunks)
            if not still_present:
                break
            await asyncio.sleep(0.4)

        assert still_present is False, f"Deleted token {token} still returned after 5s"
        stats_after_del = await client.get_statistics()
        assert stats_after_del.file_count == stats_before.file_count
