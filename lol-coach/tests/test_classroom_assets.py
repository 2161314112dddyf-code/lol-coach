import base64
from hashlib import sha256
import json

from lol_coach import classroom_assets as assets


def test_texture_and_portrait_are_scoped_to_source_version_and_content(tmp_path, monkeypatch):
    monkeypatch.setenv('LOL_COACH_MAP_ASSETS', str(tmp_path))
    png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aAzsAAAAASUVORK5CYII=')
    signature = sha256(png).hexdigest()
    monkeypatch.setattr(assets, 'MAP_PNG_SHA256', signature)
    image = tmp_path / 'minimap.png'
    image.write_bytes(png)
    (tmp_path / 'assets.json').write_text(json.dumps(dict(build=assets.BUILD, map_id=11, skin='Default',
        world_extent=assets.EXTENT, texture_file='minimap.png', texture_sha256=signature)))
    assert assets.asset_path('/assets/map11.png', assets.BUILD) == image
    assert assets.asset_path('/assets/map11.png', '16.21') is None

    icons = tmp_path / 'icons'
    icons.mkdir()
    portrait = icons / 'Pantheon.png'
    portrait.write_bytes(png)
    source = icons / '.sources.json'
    url = 'https://ddragon.leagueoflegends.com/cdn/16.22.1/img/champion/Pantheon.png'
    source.write_text(json.dumps(dict(Pantheon=dict(url=url, sha256=signature))))
    assert assets.asset_path('/assets/champions/Pantheon.png', assets.BUILD) == portrait
    assert assets.asset_path('/assets/champions/../minimap.png', assets.BUILD) is None
    assert assets.asset_path('/assets/champions/Ashe.png', assets.BUILD) is None
    source.write_text(json.dumps(dict(Pantheon=dict(url=url.replace('16.22.1', '16.21.1'), sha256=signature))))
    assert assets.asset_path('/assets/champions/Pantheon.png', assets.BUILD) is None
    image.write_bytes(png + b'changed')
    assert assets.asset_path('/assets/map11.png', assets.BUILD) is None


def test_camp_locations_are_static_and_build_bound():
    info = assets.map_info(assets.BUILD)
    assert info['extent'] == [0, 0, 14850, 14850] and info['scope'] == 'base_map'
    assert {c['kind'] for c in info['camps']} >= {'baron', 'dragon', 'red', 'blue'}
    assert all(not ({'alive', 'visible', 'respawn_at'} & c.keys()) for c in info['camps'])
    assert assets.map_info('unsupported') is None


def test_splash_is_decorative_base_skin_art_with_checked_cache(tmp_path, monkeypatch):
    monkeypatch.setenv('LOL_COACH_MAP_ASSETS', str(tmp_path))
    directory = tmp_path / 'splashes'
    directory.mkdir()
    image = directory / 'Pantheon.jpg'
    payload = b'\xff\xd8\xff' + b'example'
    image.write_bytes(payload)
    origin = 'plugins/rcp-be-lol-game-data/global/default/assets/characters/pantheon/skins/base/images/pantheon_splash_uncentered_0.jpg'
    ref = dict(champion='Pantheon', is_base=True, image_path=origin, sha256=sha256(payload).hexdigest(),
               checksum_status='xxh3_64_verified')
    receipt = directory / '.sources.json'
    receipt.write_text(json.dumps(dict(Pantheon=ref)))
    url = '/assets/splashes/Pantheon.jpg'
    assert assets.asset_path(url, assets.BUILD) == image
    assert assets.asset_path('/assets/splashes/../Pantheon.jpg', assets.BUILD) is None
    receipt.write_text(json.dumps(dict(Pantheon={**ref, 'is_base': False})))
    assert assets.asset_path(url, assets.BUILD) is None
