from __future__ import annotations

from imgvault.core.models import AssetRow
from imgvault.core.similarity import (
    delta_candidates,
    find_groups,
    non_delta_reasons,
)


def _asset(
    asset_id: int,
    *,
    phash: int = 0,
    dhash: int = 0,
    width: int = 100,
    height: int = 80,
    alpha: bool = False,
) -> AssetRow:
    return AssetRow(
        id=asset_id,
        run_id=1,
        kind="full",
        rel_path=f"img/{asset_id}.webp",
        sidecar_rel_path=None,
        group_id=None,
        base_asset_id=None,
        width=width,
        height=height,
        has_alpha=alpha,
        phash_hex=f"{phash:016x}",
        dhash_hex=f"{dhash:016x}",
        pixel_hash=f"pixel-{asset_id}",
        base_pixel_hash="",
        file_sha256="",
        target_webp_size=1000 + asset_id,
        delta_blob=None,
        delta_sha256="",
        delta_size=0,
        icc_path=None,
        source_mtime_ns=0,
    )


def test_find_groups_uses_best_of_phash_and_dhash() -> None:
    assets = [
        _asset(1, phash=0, dhash=0),
        _asset(2, phash=(1 << 64) - 1, dhash=0b11),
        _asset(3, phash=0xFFFF0000FFFF0000, dhash=0x0F0F0F0F0F0F0F0F),
    ]
    groups = find_groups(assets, threshold=8)
    assert len(groups) == 1
    assert set(groups[0].member_ids) == {1, 2}
    assert groups[0].hamming_max == 2


def test_threshold_zero_requires_exact_hash_match() -> None:
    assets = [_asset(1, phash=0, dhash=0), _asset(2, phash=1, dhash=1)]
    assert find_groups(assets, threshold=0) == []

    assets[1] = _asset(2, phash=0, dhash=0)
    groups = find_groups(assets, threshold=0)
    assert len(groups) == 1


def test_delta_candidates_require_same_geometry() -> None:
    base = _asset(1, width=100, height=80)
    same = _asset(2, width=100, height=80)
    wider = _asset(3, width=120, height=80)
    alpha = _asset(4, width=100, height=80, alpha=True)
    assets = {asset.id: asset for asset in (base, same, wider, alpha)}
    group = find_groups(list(assets.values()), threshold=8)[0]

    candidates = delta_candidates(group, assets)
    assert [asset.id for asset in candidates] == [1]
    reasons = non_delta_reasons(group, assets)
    assert reasons[3] == "different_dimensions"
    assert reasons[4] == "different_alpha"
    assert reasons[1] == "candidate"
    assert 2 not in reasons


def test_no_group_for_unrelated_hashes() -> None:
    first = _asset(1, phash=0, dhash=0)
    second = _asset(2, phash=(1 << 64) - 1, dhash=(1 << 64) - 1)
    assert find_groups([first, second], threshold=8) == []
