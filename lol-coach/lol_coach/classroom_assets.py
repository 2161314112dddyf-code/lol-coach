"""Read the versioned Map11 texture and Riot portraits from a private asset cache."""
import hashlib
import json
import os
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE = ROOT / 'data/private/minimap-20261113'
MAP_PROFILE = Path(__file__).parent / 'profiles/camps_map11_16_22.json'
BUILD = '16.22.836.1077'
DDRAGON = '16.22.1'
MAP_PNG_SHA256 = '89e72b84955a834b5c7a941926bd12407fad78556db390fb5ceafc78d88d7866'
EXTENT = [0, 0, 14850, 14850]
PORTRAIT = re.compile(r'/assets/champions/([A-Za-z][A-Za-z0-9]{0,39})\.png')
SPLASH = re.compile(r'/assets/splashes/([A-Za-z][A-Za-z0-9]{0,39})\.jpg')


def _record(root, relative):
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        return {}
    try:
        record = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def _assets_root():
    return Path(os.environ.get('LOL_COACH_MAP_ASSETS') or DEFAULT_CACHE).resolve()


def _verified_image(root, relative, expected, signature=b'\x89PNG\r\n\x1a\n'):
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not isinstance(expected, str):
        return None
    try:
        with path.open('rb') as image:
            if image.read(len(signature)) != signature:
                return None
            image.seek(0)
            if hashlib.file_digest(image, 'sha256').hexdigest() == expected:
                return path
    except OSError:
        pass
    return None


def asset_path(url, build):
    """Serve source-checked base art, or gameplay assets tied to the replay version."""
    root = _assets_root()
    splash = SPLASH.fullmatch(url)
    if splash:
        hero = splash[1]
        ref = _record(root, 'splashes/.sources.json').get(hero)
        origin = (f'plugins/rcp-be-lol-game-data/global/default/assets/characters/{hero.lower()}/'
                  f'skins/base/images/{hero.lower()}_splash_uncentered_0.jpg')
        if (not isinstance(ref, dict) or ref.get('champion') != hero or ref.get('is_base') is not True
                or ref.get('image_path') != origin or ref.get('checksum_status') != 'xxh3_64_verified'):
            return None
        return _verified_image(root, f'splashes/{hero}.jpg', ref.get('sha256'), b'\xff\xd8\xff')
    if build != BUILD:
        return None
    if url == '/assets/map11.png':
        record = _record(root, 'assets.json')
        if (record.get('build') != build or record.get('map_id') != 11 or record.get('skin') != 'Default'
                or record.get('world_extent') != EXTENT or record.get('texture_file') != 'minimap.png'
                or record.get('texture_sha256') != MAP_PNG_SHA256):
            return None
        return _verified_image(root, 'minimap.png', MAP_PNG_SHA256)
    match = PORTRAIT.fullmatch(url)
    if not match:
        return None
    hero = match[1]
    ref = _record(root, 'icons/.sources.json').get(hero)
    source_url = f'https://ddragon.leagueoflegends.com/cdn/{DDRAGON}/img/champion/{hero}.png'
    if not isinstance(ref, dict) or ref.get('url') != source_url:
        return None
    return _verified_image(root, f'icons/{hero}.png', ref.get('sha256'))


def map_info(build):
    """Geometry and static camp locations only. In-game monster presence is per frame."""
    if build != BUILD:
        return None
    profile = json.loads(MAP_PROFILE.read_bytes())
    return dict(extent=EXTENT.copy(), camps=profile['camps'], scope='base_map')
