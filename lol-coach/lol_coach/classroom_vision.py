"""Team-scoped ground estimates for a single replay clock. Unmarked ground is unknown."""
from collections import Counter
from functools import lru_cache
from hashlib import sha256
import json
import math

from .classroom_assets import BUILD, EXTENT, ROOT
from .faelights_1622 import inside_polygon
from .movement_1622 import PANTHEON, RED_JUNGLE_REPLAY, TEN_PLAYER
from .ngrid import parse_ngrid, parse_overlay
from .region_vision import allied_ward_positions, valid_time, visibility_query
from .ward_coverage import WARD_DEFINITIONS, terrain_estimate


RESOLUTION = 64
# These two exact NGRID hashes were also read from the matching 16.22 WAD
# in vision_queries_20261112/native-ground/points-300-100.json.
GRIDS = ('b7551b91dcdc3dec0228ff2df63483399b0b040552d2115b65d9fe1faf35bd93',
         '28f6738003e01a0c13fa8a2f859d2947a8743606465b42139a24c423dd311bd9')
OVERLAYS = (
    '3be8d74ce5ff9f31c3ab836f7065355ed9bcbe1230b035cdcfbba0727b054b48',
    '5162cfbfffb3313ccb359826aef1e619078d491db0d6b100564f23fdc01fc996',
    '5308b610d687a4bf22eb2df20a36f095f31e2d91132168c81b2c412173fb7be9',
    '88e9c82e64a01852a6325033b7cfedd1be5d3fac3800d2761968ec7954667d4b',
    'a5c8167f75433d2ee5cc9a7519c6e001069e529830f45f8ae7e203d46a14865e',
    'a771afc90d2ae1b9c47b58e25a5c9d0f1eb7a28e29c848957b276db970dc8d78',
    'b07fb3835f4a9b36e8d9e49c75491157eaadd2741b386fd757a328b2e02c1efd',
    'dadc1b17160886f550b3e08d170ecf0f3447b6243a69b99e510195a2f361051e')
INDEXES = {
    RED_JUNGLE_REPLAY:
        ('red-jungle-bonus.json', 'af78867b412143eb8a4ed0ec50e37f81aafc5f3db74d8af4ff2b7b69ca565f64'),
    TEN_PLAYER:
        ('ten-bonus.json', 'a80ff605fafa1fb09be12e175b4b99fb70131e0238a7a310dd8c856330e143fa'),
    PANTHEON:
        ('pantheon.json', '128136e832a2fbc93ddbb1a246dc562aa4f7009c7c4763a7cb4bdf8a538c9439'),
}
TOWER_INDEXES = {
    TEN_PLAYER: '4018b33261f3100d19d9e2e795f6372941817fac77dc6e813aa878ceab34f9c4',
    RED_JUNGLE_REPLAY: '78a1761700e1e0b334a55afe5582f70a497984f38c07075a7f4a160159f9b14c',
}
PROBES = {'ground:blue-side-gromp-camp': (2112, 8450), 'ground:red-side-gromp-camp': (12678, 6430)}


def _verified(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError('vision asset digest mismatch')
    return raw


@lru_cache(maxsize=1)
def _terrain():
    root = ROOT / 'data/private/map-assets'
    try:
        grids = [parse_ngrid(_verified(root / (k+'.aimesh_ngrid'), k)) for k in GRIDS]
        rectangles = []
        for key in OVERLAYS:
            raw = _verified(root / (key+'.ngrid_overlay'), key)
            for r in parse_overlay(raw, grids[0].width, grids[0].height)['regions']:
                rectangles.append((r['x'], r['z'], r['x']+r['width'], r['z']+r['height']))
        return grids, rectangles
    except (OSError, ValueError):
        return None


def _read_index(source_sha256, files):
    if source_sha256 not in files:
        return None
    name, expected = files[source_sha256]
    path = ROOT / 'data/private/vision_queries_20261112/native-ground' / name
    try:
        index = json.loads(_verified(path, expected))
    except (OSError, ValueError):
        return None
    if index.get('version') != BUILD or index.get('source_sha256') != source_sha256:
        return None
    return index


@lru_cache(maxsize=3)
def _index(source_sha256):
    index = _read_index(source_sha256, INDEXES)
    if index is None and source_sha256 == RED_JUNGLE_REPLAY:
        index = _read_index(source_sha256, {
            RED_JUNGLE_REPLAY: ('red-jungle.json', '7a248a01c5b27a378a887fd973e781446dcde56a472e8e89bb3e63682d4517c2')})
    if index is None:
        return None
    # Only exact stationary probes are eligible; hero reveals cannot supply ground pixels.
    index['observations'] = [r for r in index['observations']
                             if r['subject'] in PROBES and r['mode'] == 'transition']
    index['enemy_positions_in_view'] = []
    return index


@lru_cache(maxsize=2)
def _towers(source_sha256):
    expected = TOWER_INDEXES.get(source_sha256)
    if expected:
        root = ROOT / 'data/private/vision_queries_20261112/native-ground'
        for path in root.glob('towers-*.json'):
            index = _read_index(source_sha256,{source_sha256:(path.name,expected)})
            if index is not None:
                return index
    return None


def _fresh(row, team, at):
    return (row.get('team', team) == team and row.get('team_id', team) == team
            and row.get('status') not in ('last_seen', 'dead') and row.get('alive') is not False
            and valid_time(row.get('at')) and 0 <= at-row['at'] <= 1
            and all(type(row.get(k)) in (float, int) and math.isfinite(row[k]) for k in ('x', 'z')))


def _box(x0, z0, x1, z1):
    size = EXTENT[2] / RESOLUTION
    for row in range(max(0, math.floor((EXTENT[3]-z1)/size)), min(RESOLUTION, math.ceil((EXTENT[3]-z0)/size))):
        for col in range(max(0, math.floor(x0/size)), min(RESOLUTION, math.ceil(x1/size))):
            yield row, col, ((col+.5)*size, EXTENT[3]-(row+.5)*size)


def _runs(cells):
    runs = []
    for row, col in sorted(cells):
        if runs and runs[-1][0] == row and runs[-1][2] == col:
            runs[-1][2] = col + 1
        else:
            runs.append([row, col, col+1])
    return runs


def _add_geometry(cells, terrain, x, z, radius):
    grids, overlays = terrain
    grid = grids[0]
    def inside_world(point):
        return (grid.bounds_min[0] <= point[0] < grid.bounds_max[0]
                and grid.bounds_min[2] <= point[1] < grid.bounds_max[2])
    if not inside_world((x, z)):
        return
    for row, col, target in _box(x-radius, z-radius, x+radius, z+radius):
        if (row, col) in cells or math.dist((x,z), target) > radius or not inside_world(target):
            continue
        if terrain_estimate(grids, overlays, [(x,z)], target, radius)[0] == 'clear':
            cells.add((row, col))


@lru_cache(maxsize=24)
def _tower_cells(x, z):
    cells = set()
    _add_geometry(cells, _terrain(), x, z, 1350)
    return frozenset(cells)


def vision_at(build, team, at, units, minions, *, source_sha256=None):
    """units/minions are from the same team's map read model at this clock."""
    if team not in (100, 200) or not valid_time(at):
        raise ValueError('Invalid vision team or clock')
    cells, probes, wards, ward_markers = set(), [], [], []
    sources = Counter()
    terrain = _terrain() if build == BUILD else None
    index = _index(source_sha256) if build == BUILD else None
    tower_index = _towers(source_sha256) if build == BUILD else None
    if index and at <= index['end_seconds']:
        for key, (x, z) in PROBES.items():
            result = visibility_query([index], team, key, at)
            if result['visible'] is not None:
                probes.append(dict(x=x, z=z, visible=result['visible'], at=at,
                                   sampled_at=max(r['time_seconds'] for r in result['evidence']),
                                   basis=result['basis'], methods=result['methods'],
                                   records=[{k: e['source'][k] for k in ('kind', 'chunk', 'offset', 'opcode')
                                             if k in e['source']} for e in result['evidence']]))
        wards = allied_ward_positions([index], team, at)
        active_bonus_wards = {w['subject'] for w in wards if 'faelight_pad' in w}
        for bonus in index.get('faelight_intervals') or []:
            if (bonus['team_id'] != team or not bonus['start_seconds'] <= at < bonus['start_seconds']+45
                    or 'entity:'+hex(bonus['entity_id']) not in active_bonus_wards
                    or (bonus['end_seconds'] is not None and bonus['end_seconds'] <= at)):
                continue
            points = bonus['polygon_xz']
            xs, zs = zip(*points)
            for row, col, target in _box(min(xs), min(zs), max(xs), max(zs)):
                if inside_polygon(points, target):
                    cells.add((row, col))
            sources['faelight'] += 1

    if terrain:
        if tower_index and at <= tower_index['end_seconds']:
            for tower in tower_index['towers']:
                if (tower['team_id'] != team or max(tower['registered']['at'], tower['available_at_seconds']) > at
                        or tower['destroyed'] is not None and at >= tower['destroyed']['at']):
                    continue
                cells.update(_tower_cells(*tower['map_reference_xz']))
                sources['tower'] += 1
        # Ordinary champion baseline (LoL Wiki, Sight), not a verified per-frame effective radius.
        # A champion's current nearsight, brush interactions and changing terrain can differ.
        for unit in units:
            if unit.get('relation') in ('self', 'ally') and _fresh(unit, team, at):
                _add_geometry(cells, terrain, unit['x'], unit['z'], 1350)
                sources['champion'] += 1
        for m in minions:
            if m.get('kind') in ('melee', 'ranged', 'siege') and _fresh(m, team, at):
                # When the lane layer interpolates a movement order, light ground
                # from the fresh sampled origin, not the interpolated destination.
                origin = m.get('sampled_xz') if m.get('status') == 'estimated' else (m['x'], m['z'])
                if not origin or len(origin) != 2 or not all(type(k) in (int, float) and math.isfinite(k) for k in origin):
                    continue
                _add_geometry(cells, terrain, *origin, 1200)
                sources['minion'] += 1
    for ward in wards:
        family = ward['family']
        if family not in ('sight_ward', 'control_ward'):
            continue
        # Unknown individual trinket level: limit to the minimum nominal lifetime.
        if family == 'sight_ward' and at-ward['placed_at'] >= 90:
            continue
        ward_markers.append(dict(x=ward['xz'][0], z=ward['xz'][1], family=family,
                                 placed_at=ward['placed_at'], sampled_at=ward['sampled_at']))
        if terrain:
            _add_geometry(cells, terrain, *ward['xz'], WARD_DEFINITIONS[family][1])
            sources['ward'] += 1
    return dict(team=team, at=at, resolution=RESOLUTION, estimated_runs=_runs(cells), probes=probes, wards=ward_markers,
                sources=dict(sources), terrain='base_navgrids' if terrain else 'unavailable',
                indexed=dict(wards=bool(index and at <= index['end_seconds']),
                             faelights=bool(index and at <= index['end_seconds'] and index.get('faelight_intervals') is not None),
                             towers=bool(tower_index and at <= tower_index['end_seconds'])),
                outside='unknown', hero_radius_basis='https://wiki.leagueoflegends.com/en-us/Sight',
                tower_radius_basis='https://wiki.leagueoflegends.com/en-us/Turret')
