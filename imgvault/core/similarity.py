from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

from imgvault.core.hashing import hamming, hex_to_hash
from imgvault.core.models import AssetRow

BAND_BITS = 16
BAND_COUNT = 4
MAX_CANDIDATES = 400
MAX_GROUP_MEMBERS = 500


@dataclass(slots=True)
class SimilarGroup:
    base_id: int
    member_ids: list[int] = field(default_factory=list)
    hamming_max: int = 0
    estimated_savings: int = 0

    @property
    def size(self) -> int:
        return len(self.member_ids)


def _bands(value: int) -> list[int]:
    mask = (1 << BAND_BITS) - 1
    return [(value >> (BAND_BITS * i)) & mask for i in range(BAND_COUNT)]


@lru_cache(maxsize=128)
def _difference_masks(radius: int) -> tuple[int, ...]:
    if radius <= 0:
        return (0,)
    masks: list[int] = []
    for bits in range(radius + 1):
        for combo in _combinations(bits):
            value = 0
            for bit in combo:
                value |= 1 << bit
            masks.append(value)
    return tuple(masks)


def _combinations(bits: int):
    if bits == 0:
        yield ()
        return
    indices = list(range(BAND_BITS))
    for first in range(0, BAND_BITS - bits + 1):
        if bits == 1:
            yield (indices[first],)
        else:
            yield from _combos_from(indices, first, bits)


def _combos_from(indices: list[int], start: int, remaining: int):
    if remaining == 0:
        yield ()
        return
    for index in range(start, len(indices) - remaining + 1):
        for tail in _combos_from(indices, index + 1, remaining - 1):
            yield (indices[index],) + tail


def _compatible(a: AssetRow, b: AssetRow) -> bool:
    return a.width == b.width and a.height == b.height and a.has_alpha == b.has_alpha


def find_groups(assets: list[AssetRow], threshold: int) -> list[SimilarGroup]:
    if len(assets) < 2:
        return []
    threshold = max(0, min(16, int(threshold)))
    radius = min(3, max(1, (threshold + BAND_COUNT - 1) // BAND_COUNT))
    masks = _difference_masks(radius)

    by_id = {asset.id: asset for asset in assets}
    phashes: dict[int, int] = {
        asset.id: hex_to_hash(asset.phash_hex) for asset in assets if asset.phash_hex
    }
    dhashes: dict[int, int] = {
        asset.id: hex_to_hash(asset.dhash_hex) for asset in assets if asset.dhash_hex
    }
    ids = list(phashes)
    if len(ids) < 2:
        return []

    indexes: list[dict[int, list[int]]] = []
    bands_by_hash: list[dict[int, list[int]]] = []
    for hashes in (phashes, dhashes):
        index: dict[int, list[int]] = {}
        bands_by_id: dict[int, list[int]] = {}
        for asset_id, value in hashes.items():
            bands = _bands(value)
            bands_by_id[asset_id] = bands
            for band_index, band_value in enumerate(bands):
                index.setdefault(band_index, {}).setdefault(band_value, []).append(asset_id)
        indexes.append(index)
        bands_by_hash.append(bands_by_id)

    adjacency: dict[int, list[int]] = {}
    for asset_id in ids:
        seen: set[int] = set()
        for index, bands_by_id in zip(indexes, bands_by_hash):
            bands = bands_by_id.get(asset_id)
            if bands is None:
                continue
            for band_index, band_value in enumerate(bands):
                bucket_map = index[band_index]
                for diff in masks:
                    candidates = bucket_map.get(band_value ^ diff)
                    if candidates:
                        seen.update(candidates)
        seen.discard(asset_id)
        matches: list[int] = []
        for other_id in seen:
            distance = _distance(phashes, dhashes, asset_id, other_id)
            if distance <= threshold:
                matches.append(other_id)
                if len(matches) >= MAX_CANDIDATES:
                    break
        adjacency[asset_id] = matches

    same_dim_neighbors: dict[int, int] = {}
    for asset_id, neighbors in adjacency.items():
        asset = by_id[asset_id]
        same_dim_neighbors[asset_id] = sum(
            1 for other in neighbors if _compatible(asset, by_id[other])
        )

    unassigned = set(ids)
    order = sorted(
        ids,
        key=lambda aid: (
            -same_dim_neighbors.get(aid, 0),
            -by_id[aid].target_webp_size,
            aid,
        ),
    )
    groups: list[SimilarGroup] = []
    for base_id in order:
        if base_id not in unassigned:
            continue
        base = by_id[base_id]
        members = [base_id]
        max_distance = 0
        for other_id in adjacency.get(base_id, []):
            if other_id not in unassigned or other_id == base_id:
                continue
            if len(members) >= MAX_GROUP_MEMBERS:
                break
            members.append(other_id)
            max_distance = max(
                max_distance, _distance(phashes, dhashes, base_id, other_id)
            )
        if len(members) < 2:
            continue
        for member in members:
            unassigned.discard(member)
        groups.append(
            SimilarGroup(
                base_id=base_id,
                member_ids=members,
                hamming_max=max_distance,
            )
        )
    return groups


def _distance(
    phashes: dict[int, int], dhashes: dict[int, int], a: int, b: int
) -> int:
    distances: list[int] = []
    if a in phashes and b in phashes:
        distances.append(hamming(phashes[a], phashes[b]))
    if a in dhashes and b in dhashes:
        distances.append(hamming(dhashes[a], dhashes[b]))
    return min(distances) if distances else 1 << 30


def delta_candidates(group: SimilarGroup, assets: dict[int, AssetRow]) -> list[AssetRow]:
    base = assets[group.base_id]
    result: list[AssetRow] = []
    for asset_id in group.member_ids:
        if asset_id == group.base_id:
            continue
        candidate = assets[asset_id]
        if _compatible(base, candidate):
            result.append(candidate)
    return result


def non_delta_reasons(group: SimilarGroup, assets: dict[int, AssetRow]) -> dict[int, str]:
    base = assets[group.base_id]
    reasons: dict[int, str] = {}
    for asset_id in group.member_ids:
        if asset_id == group.base_id:
            continue
        candidate = assets[asset_id]
        if candidate.width != base.width or candidate.height != base.height:
            reasons[asset_id] = "different_dimensions"
        elif candidate.has_alpha != base.has_alpha:
            reasons[asset_id] = "different_alpha"
        else:
            reasons[asset_id] = "candidate"
    return reasons
