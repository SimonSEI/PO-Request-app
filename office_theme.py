"""One look for every page: the shared top bar, icons, font, logo and stylesheet.

The pages are many separate templates, so what they share lives here:
  - topbar() and icon() are available in every template;
  - /ui/theme.css is added to the end of every page's <head>. Its top part (font, top bar, icons)
    applies everywhere; the rest applies only to pages marked <html class="sx">.
Used by the Office App (app.py) and by Pumps when it runs on its own (pumps_server.py).
"""
import functools
import hashlib
import os

from flask import send_from_directory, url_for
from markupsafe import Markup, escape

UI_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'office_assets', 'ui')
_FILES = {'theme.css': 'text/css', 'inter.woff2': 'font/woff2', 'logo.png': 'image/png'}
# Full-colour picture for each app, shown on the dashboard and Admin Panel.
APP_ICONS = sorted(f[:-4] for f in os.listdir(os.path.join(UI_DIR, 'apps')) if f.endswith('.svg'))
_FILES.update({f'apps/{n}.svg': 'image/svg+xml' for n in APP_ICONS})

# Line icons on a 24px grid, drawn in the current text colour.
ICONS = {
    'back': '<path d="M19 12H5M11 18l-6-6 6-6"/>',
    'po': '<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V3a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v1M9 10h6M9 14h6M9 18h3"/>',
    'mic': '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4"/>',
    'community': '<path d="m2.500 11 6-5 6 5v9h-12z"/><path d="M6.500 20v-5h4v5M14.500 9.500l2-1.700 5 4.200v8h-7M18 14v.01M18 17v.01"/>',
    'build': '<path d="M4 21V8l8-5 8 5v13M4 21h16M9 21v-6h6v6M9 10h.01M15 10h.01"/>',
    'pump': '<path d="M12 3c3.600 4.200 6 7.400 6 10.800a6 6 0 0 1-12 0C6 10.400 8.400 7.200 12 3z"/><path d="M9.500 14a2.500 2.500 0 0 0 2.500 2.500"/>',
    'chart': '<path d="M4 20V11M10 20V4M16 20v-6M21 20H3"/>',
    'trend': '<path d="m3 17 6-6 4 4 8-9M15 6h6v6"/>',
    'sun': '<circle cx="12" cy="12" r="4"/><path d="M12 2v2.500M12 19.500V22M2 12h2.500M19.500 12H22M5 5l1.700 1.700M17.300 17.300 19 19M5 19l1.700-1.700M17.300 6.700 19 5"/>',
    'users': '<circle cx="9" cy="8" r="3.500"/><path d="M2.500 20c0-3.500 2.900-5.500 6.500-5.500s6.500 2 6.500 5.500M16 4.800a3.500 3.500 0 0 1 0 6.400M18 14.900c2.100.7 3.500 2.400 3.500 5.100"/>',
    'user': '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.600-6.500 8-6.500s8 2.500 8 6.500"/>',
    'shield': '<path d="M12 2.500 20 6v5.500c0 5-3.400 8.500-8 10-4.600-1.500-8-5-8-10V6z"/><path d="m8.800 12 2.200 2.200 4.200-4.400"/>',
    'key': '<circle cx="8" cy="15" r="4.500"/><path d="m11.300 11.700 8.200-8.200M16 7l3 3"/>',
    'folder': '<path d="M3 6a1 1 0 0 1 1-1h5l2 2.500h9a1 1 0 0 1 1 1V18a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z"/>',
    'database': '<ellipse cx="12" cy="5.500" rx="8" ry="3"/><path d="M4 5.500v13c0 1.700 3.600 3 8 3s8-1.300 8-3v-13M4 12c0 1.700 3.600 3 8 3s8-1.300 8-3"/>',
    'wrench': '<path d="M14.500 6.500a4.500 4.500 0 0 1 6-3.200l-3 3 .5 2 2 .5 1-1.300a4.500 4.500 0 0 1-6.200 5.300l-7.300 7.300a2.100 2.100 0 0 1-3-3l7.300-7.300a4.500 4.500 0 0 1 2.700-3.300z"/>',
    'receipt': '<path d="M5 2.500v19l2.500-1.500 2.250 1.500L12 20l2.250 1.500L16.500 20l2.500 1.500v-19L16.500 4l-2.250-1.500L12 4 9.750 2.500 7.500 4zM9 9h6M9 13h6"/>',
    'calendar': '<rect x="3" y="4" width="18" height="17" rx="2"/><path d="M3 9.500h18M8 2v4M16 2v4"/>',
    'search': '<circle cx="11" cy="11" r="6.500"/><path d="m16 16 5 5"/>',
    'home': '<path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z"/>',
    'doc': '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/>',
    'clock': '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.500 2"/>',
    'briefcase': '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8.500 7V5a1.500 1.500 0 0 1 1.500-1.500h4A1.500 1.500 0 0 1 15.500 5v2M3 12.500h18"/>',
    'signout': '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>',
}


def icon(name):
    return Markup(f'<svg class="sx-i" viewBox="0 0 24 24" aria-hidden="true">{ICONS[name]}</svg>')


@functools.lru_cache(maxsize=None)
def app_icon(name):
    with open(os.path.join(UI_DIR, 'apps', f'{name}.svg'), 'rb') as f:
        v = hashlib.sha256(f.read()).hexdigest()[:10]
    return Markup(f'<img class="app-ico" src="/ui/apps/{name}.svg?v={v}" alt="" width="60" height="60">')


def topbar(title, back='/dashboard', back_label='Apps', signout=False, i18n='', cls='', caller=None):
    """The bar at the top of every page: way back, logo, page name, the page's buttons, sign out.

    In a template: {% call topbar('Manage Jobs', back='/office_admin', back_label='Admin') %}buttons{% endcall %}
    """
    left = (f'<a class="sx-back" href="{escape(back)}">{icon("back")}<span>{escape(back_label)}</span></a>'
            if back else '')
    tag = f' data-i18n="{escape(i18n)}"' if i18n else ''
    out = (f'<a class="sx-out" href="{url_for("logout")}">{icon("signout")}<span data-i18n="logout">Sign Out</span></a>'
           if signout else '')
    acts = (caller() if caller else '') + Markup(out)
    return Markup(f'<header class="sx-top {escape(cls)}">{left}<img class="sx-logo" src="/ui/logo.png" '
                  f'alt="Stahlman-England" width="50" height="27"><h1 class="sx-name"{tag}>{escape(title)}</h1>'
                  f'<div class="sx-acts">{acts}</div></header>')


_INSTALL_TABS = (('jobs', 'Jobs', '/installation'), ('schedule', 'Schedule', '/installation/schedule'),
                 ('crews', 'Crews', '/installation/crews'), ('rate-card', 'Expense Catalog', '/installation/rate-card'),
                 ('vendor-invoices', 'Vendor Invoices', '/installation/vendor-invoices'),
                 ('change-orders', 'Change Orders', '/installation/all-change-orders'))


def install_bar(title, active, actions='', caller=None):
    """The Installation app's top bar, with its section tabs underneath."""
    inside = active in ('job', 'proposal')      # a job or proposal goes back to the job list, not out of the app
    acts = caller() if caller else actions
    tabs = ''.join(f'<a href="{url}"{" class=on" if key == active or (inside and key == "jobs") else ""}>{label}</a>'
                   for key, label, url in _INSTALL_TABS)
    return Markup(f'<div class="sx-head">{topbar(title, "/installation" if inside else "/dashboard", "Jobs" if inside else "Apps", caller=lambda: Markup(acts))}'
                  f'<nav class="sx-tabs">{tabs}</nav></div>')


def _version():
    with open(os.path.join(UI_DIR, 'theme.css'), 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()[:10]


def init_theme(app):
    link = f'<link rel="stylesheet" href="/ui/theme.css?v={_version()}">'.encode()
    app.jinja_env.globals.update(topbar=topbar, icon=icon, app_icon=app_icon, install_bar=install_bar)

    @app.route('/ui/<path:name>')
    def ui_file(name):
        if name not in _FILES:
            return 'Not found', 404
        return send_from_directory(UI_DIR, name, mimetype=_FILES[name], max_age=86400 * 30)

    @app.after_request
    def add_theme(response):
        if response.mimetype != 'text/html' or response.direct_passthrough or response.is_streamed:
            return response
        body = response.get_data()
        i = body.find(b'</head>')
        if i != -1 and b'/ui/theme.css' not in body[:i]:
            response.set_data(body[:i] + link + body[i:])
        return response
