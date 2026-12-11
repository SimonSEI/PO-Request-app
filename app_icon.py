"""
The app's icon: the Stahlman-England logo on a white tile.

It shows on the browser tab, in bookmarks, and on a phone's home screen when
someone uses "Add to Home Screen". init_app(app) adds:

    /favicon.ico, /favicon-32.png        browser tab
    /apple-touch-icon.png                iPhone / iPad home screen (180 px)
    /app-icon-192.png, /app-icon-512.png Android home screen
    /app-icon-maskable-512.png           Android (logo kept in the safe zone)
    /manifest.webmanifest                lets phones install the app

and puts the matching <link> tags into every HTML page's <head>, so no page
template has to change.

Where the logo comes from, first that works:
  1. static/brand-logo.png next to this file (commit the logo here to pin it)
  2. APP_LOGO_URL, default the logo on stahlman-england.com
  3. an "SE" monogram, so the app always has an icon; a failed download is
     tried again after 10 minutes.
"""
import io
import json
import os
import re
import threading
import time

from flask import Response, request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOGO_FILE = os.path.join(BASE_DIR, 'static', 'brand-logo.png')
LOGO_URL = os.environ.get(
    'APP_LOGO_URL',
    'https://www.stahlman-england.com/wp-content/uploads/stahlman-england-logo.png')
BRAND_BLUE = '#1E3A8A'
RETRY_SECONDS = 600

_lock = threading.Lock()
_cache = {'logo': None, 'fallback_until': 0.0, 'pngs': {}}


def _load_logo():
    """The logo as an RGBA image cropped to its content, or None."""
    from PIL import Image
    data = None
    if os.path.exists(LOGO_FILE):
        with open(LOGO_FILE, 'rb') as f:
            data = f.read()
    elif LOGO_URL:
        try:
            import requests
            r = requests.get(LOGO_URL, timeout=8,
                             headers={'User-Agent': 'OfficeApp-icon/1.0'})
            if r.ok and r.content:
                data = r.content
        except Exception as e:  # network down, DNS, timeout
            print(f"App icon: couldn't download the logo ({e}); using the monogram for now")
    if not data:
        return None
    try:
        img = Image.open(io.BytesIO(data)).convert('RGBA')
    except Exception as e:
        print(f"App icon: the logo isn't a readable image ({e})")
        return None
    # Trim transparent or white margins so the logo fills the tile.
    alpha_box = img.getchannel('A').getbbox()
    if alpha_box:
        img = img.crop(alpha_box)
    bg = Image.new('RGBA', img.size, (255, 255, 255, 255))
    flat = Image.alpha_composite(bg, img).convert('L')
    ink_box = flat.point(lambda v: 255 if v < 245 else 0).getbbox()
    if ink_box:
        img = img.crop(ink_box)
    return img


def _logo():
    with _lock:
        if _cache['logo'] is not None:
            return _cache['logo']
        if time.time() < _cache['fallback_until']:
            return None
        logo = _load_logo()
        if logo is None:
            _cache['fallback_until'] = time.time() + RETRY_SECONDS
        else:
            _cache['logo'] = logo
            _cache['pngs'].clear()   # drop monogram icons made while waiting
        return logo


def _monogram(size):
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new('RGBA', (size, size), BRAND_BLUE)
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=int(size * 0.42))
    except TypeError:   # Pillow < 10.1
        font = ImageFont.load_default()
    draw.text((size / 2, size / 2), 'SE', fill='white', font=font, anchor='mm')
    return img


def _render(size, fill):
    """A square icon `size` px wide, the logo taking `fill` of its width."""
    from PIL import Image
    logo = _logo()
    if logo is None:
        return _monogram(size), False
    tile = Image.new('RGBA', (size, size), (255, 255, 255, 255))
    box = int(size * fill)
    scale = min(box / logo.width, box / logo.height)
    w, h = max(1, round(logo.width * scale)), max(1, round(logo.height * scale))
    mark = logo.resize((w, h), Image.LANCZOS)
    tile.alpha_composite(mark, ((size - w) // 2, (size - h) // 2))
    return tile, True


def _png(key, size, fill, fmt='PNG'):
    cached = _cache['pngs'].get(key)
    if cached:
        return cached
    img, is_logo = _render(size, fill)
    buf = io.BytesIO()
    if fmt == 'ICO':
        img.save(buf, format='ICO', sizes=[(16, 16), (32, 32), (48, 48)])
    else:
        img.convert('RGB').save(buf, format='PNG', optimize=True)
    out = buf.getvalue()
    if is_logo:
        _cache['pngs'][key] = out
    return out


ICONS = {
    # path: (size, share of the tile the logo may use, format, mimetype)
    '/favicon.ico': (48, 0.92, 'ICO', 'image/x-icon'),
    '/favicon-32.png': (32, 0.92, 'PNG', 'image/png'),
    '/apple-touch-icon.png': (180, 0.80, 'PNG', 'image/png'),
    '/app-icon-192.png': (192, 0.80, 'PNG', 'image/png'),
    '/app-icon-512.png': (512, 0.80, 'PNG', 'image/png'),
    '/app-icon-maskable-512.png': (512, 0.62, 'PNG', 'image/png'),
}

HEAD_TAGS = (
    '<link rel="icon" href="/favicon.ico" sizes="any">'
    '<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32.png">'
    '<link rel="apple-touch-icon" href="/apple-touch-icon.png">'
    '<link rel="manifest" href="/manifest.webmanifest">'
    '<meta name="apple-mobile-web-app-title" content="{short}">'
    '<meta name="theme-color" content="#ffffff">'
)
_HEAD_END = re.compile(rb'</head\s*>', re.I)


def init_app(app, name='Stahlman-England Office App', short_name='S-E Office'):
    head_tags = HEAD_TAGS.format(short=short_name).encode()

    def make_view(path, size, fill, fmt, mime):
        def view():
            body = _png(path, size, fill, fmt)
            resp = Response(body, mimetype=mime)
            resp.headers['Cache-Control'] = 'public, max-age=86400'
            return resp
        view.__name__ = 'app_icon_' + re.sub(r'\W', '_', path.strip('/'))
        return view

    for path, (size, fill, fmt, mime) in ICONS.items():
        app.add_url_rule(path, view_func=make_view(path, size, fill, fmt, mime))

    def manifest():
        body = {
            'name': name,
            'short_name': short_name,
            'start_url': '/',
            'scope': '/',
            'display': 'standalone',
            'background_color': '#ffffff',
            'theme_color': '#ffffff',
            'icons': [
                {'src': '/app-icon-192.png', 'sizes': '192x192', 'type': 'image/png'},
                {'src': '/app-icon-512.png', 'sizes': '512x512', 'type': 'image/png'},
                {'src': '/app-icon-maskable-512.png', 'sizes': '512x512',
                 'type': 'image/png', 'purpose': 'maskable'},
            ],
        }
        resp = Response(json.dumps(body), mimetype='application/manifest+json')
        resp.headers['Cache-Control'] = 'public, max-age=3600'
        return resp
    app.add_url_rule('/manifest.webmanifest', view_func=manifest,
                     endpoint='app_icon_manifest')

    @app.after_request
    def _add_icon_links(response):
        if (response.mimetype != 'text/html' or response.direct_passthrough
                or response.is_streamed or request.method != 'GET'):
            return response
        body = response.get_data()
        if b'rel="apple-touch-icon"' in body:
            return response
        m = _HEAD_END.search(body)
        if not m:
            return response
        response.set_data(body[:m.start()] + head_tags + body[m.start():])
        return response

    # The routes have to work signed out: browsers and phones fetch them
    # without a session.
    return app
