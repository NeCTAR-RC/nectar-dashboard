import base64
import copy
from html.parser import HTMLParser
import os
import re
import shutil
import sys
import tempfile

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.template.loader import get_template
from django.template.loader import render_to_string
from django.template import TemplateDoesNotExist
from django import test
from django.test import client as test_client
from django.urls import path
from django.views import defaults
from horizon import exceptions as horizon_exceptions

from nectar_dashboard import error_pages


THEME_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), '..', '..', 'theme')
)
THEME_TEMPLATES = os.path.join(THEME_DIR, 'templates')
THEME_FAVICON = os.path.join(THEME_DIR, 'img', 'favicon.ico')
PLAIN_500 = os.path.join(THEME_TEMPLATES, error_pages.PAGE_500)
REFRESH_SCRIPT = os.path.normpath(
    os.path.join(THEME_DIR, '..', 'tools', 'refresh_500_page.py')
)

PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
STATIC_FAVICON = (
    '<link rel="icon" href="/static/themes/nectar/img/favicon.ico">'
)

HOME = ('Go home', '/')
HELP = ('Request help', 'https://support.ehelp.edu.au/support/tickets/new')
NEW_TAB_HINT = ' (opens in a new tab)'

# The status link inside the 500 subheading, as parsed: a plain text link
# (no class attribute) that opens in a new tab.
STATUS_INLINE = {
    'href': 'https://status.rc.nectar.org.au/',
    'target': '_blank',
    'rel': 'noopener',
    'text': 'system status page' + NEW_TAB_HINT,
    'in_subheading': True,
    'before_h1': False,
}

# Per page: title, heading, subheading (visible text, which also catches a
# line break or extra space the status include could add mid-sentence), the
# action links in order and the links inside the subheading.
PAGES = {
    '403': (
        '403 Forbidden',
        'You don’t have access to this page',
        'Your account doesn’t have permission to view this content. Check '
        'that you’re working in the right project, or ask your project '
        'lead to grant you access. If you think you should have access, '
        'log out and log in again.',
        (HOME, HELP),
        (),
    ),
    '404': (
        '404 Not found',
        'We couldn’t find that page',
        'The page you’re looking for doesn’t exist or may have moved. Check '
        'the address, or return to the dashboard.',
        (HOME, HELP),
        (),
    ),
    '500': (
        '500 Server error',
        'Something went wrong on our end',
        'The dashboard had a problem processing your request. Please try '
        'again in a few minutes, or check the system status page for known '
        'issues. If the problem continues, let us know.',
        (HOME, HELP),
        (STATUS_INLINE,),
    ),
}

BUTTON_CLASSES = ('btn btn-primary', 'btn btn-default')

# The attribute the page's script finds the first action by, to turn
# "Go home" into "Go back".
BACK_HOOK = 'data-error-back'

# Which pseudo-elements draw a chevron; btn-default has none.
CHEVRON_SELECTORS = {'.btn-primary::after', '.btn-back::before'}

# The colours of the theme's global link, copied by hand from
# theme/_variables.scss and theme/_styles.scss. Nothing reads the theme
# here: when its link colours change, change these with them.
LINK_TOKENS = {
    '--purple': '#8E489B',
    '--text': '#16161d',
    '--blue': '#00A2C4',
}

# Declarations each graphic needs under prefers-reduced-motion so its still
# frame is complete: (selector after the #errNNN root, property, value).
STILL_FRAME_RULES = {
    '403': [('.question', 'opacity', '1')],
    '404': [
        ('.meridian:nth-of-type(1)', 'transform', 'scaleX(0.85)'),
        ('.meridian:nth-of-type(2)', 'transform', 'scaleX(0.5)'),
        ('.meridian:nth-of-type(3)', 'transform', 'scaleX(0.15)'),
    ],
    '500': [
        ('.puff:nth-of-type(1)', 'opacity', '0.09'),
        (
            '.puff:nth-of-type(1)',
            'transform',
            'translate(12.7px,-81.6px)scale(1.51)',
        ),
        ('.puff:nth-of-type(2)', 'opacity', '0.38'),
        (
            '.puff:nth-of-type(2)',
            'transform',
            'translate(8.3px,-53.2px)scale(1.19)',
        ),
        ('.puff:nth-of-type(3)', 'opacity', '0.52'),
        (
            '.puff:nth-of-type(3)',
            'transform',
            'translate(1.9px,-12.1px)scale(0.73)',
        ),
    ],
}
STILL_FRAME_COMMON = [
    ('*', 'animation', 'none!important'),
    ('.wings-down', 'opacity', '0'),
]


def reduced_motion_declarations(html, code):
    """Map (selector, property) to value, whitespace removed, for the rules
    in the graphic's prefers-reduced-motion block.
    """
    svg = html[html.index(f'<svg id="err{code}"') :]
    style = svg[: svg.index('</style>')]
    block = style[style.index('@media (prefers-reduced-motion: reduce)') :]
    declarations = {}
    rules = re.findall(r'#err\d+ ([^{}]+?)\s*\{([^}]*)\}', block)
    for selector, body in rules:
        for declaration in body.split(';'):
            if ':' in declaration:
                prop, value = declaration.split(':', 1)
                declarations[selector, prop.strip()] = re.sub(r'\s', '', value)
    return declarations


def page_stylesheet(html):
    """The page's inlined stylesheet: the first style element in the head."""
    head = html[: html.index('</head>')]
    return head[
        head.index('<style>') + len('<style>') : head.index('</style>')
    ]


def css_rules(css):
    """Map each selector of the top-level rules in css to its declarations.

    Comments and @media blocks are left out. A selector in several rules
    gets their declarations merged, later ones winning, as in the cascade.
    Values keep single spaces only.
    """
    css = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
    css = re.sub(r'@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}', '', css)
    rules = {}
    for selector_list, body in re.findall(r'([^{}]+)\{([^}]*)\}', css):
        declarations = {}
        for declaration in body.split(';'):
            if ':' in declaration:
                prop, value = declaration.split(':', 1)
                declarations[prop.strip()] = ' '.join(value.split())
        for selector in selector_list.split(','):
            rules.setdefault(selector.strip(), {}).update(declarations)
    return rules


class ErrorPageParser(HTMLParser):
    """Collects the parts of an error page the tests assert on.

    Links inside the actions nav go to links; any other link goes to
    other_links, with where it sits (inside the subheading, before the h1).
    Subheading text is what a sighted reader sees, so visually hidden text
    is left out of it and it compares with the agreed copy; link text keeps
    it, because it is part of the link's accessible name.
    """

    def __init__(self):
        super().__init__()
        self.title = ''
        self.h1s = []
        self.subheadings = []
        self.navs = []
        self.links = []
        self.other_links = []
        self.scripts = []
        self.svgs = []
        self._capture = None
        self._in_nav = False
        self._in_hidden = False
        self._link = None
        self._link_list = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'title' and not self.svgs:
            self._capture = 'title'
        elif tag == 'h1':
            self.h1s.append('')
            self._capture = 'h1'
        elif tag == 'p' and attrs.get('class') == 'error-subheading':
            self.subheadings.append('')
            self._capture = 'subheading'
        elif tag == 'nav':
            self.navs.append(attrs)
            self._in_nav = True
        elif tag == 'a' and self._in_nav:
            self._link = dict(attrs, text='', before_h1=not self.h1s)
            self._link_list = self.links
        elif tag == 'a':
            self._link = dict(
                attrs,
                text='',
                in_subheading=self._capture == 'subheading',
                before_h1=not self.h1s,
            )
            self._link_list = self.other_links
        elif tag == 'span' and attrs.get('class') == 'visually-hidden':
            self._in_hidden = True
        elif tag == 'script':
            self.scripts.append('')
            self._capture = 'script'
        elif tag == 'svg':
            self.svgs.append(attrs)

    def handle_endtag(self, tag):
        if tag in ('title', 'h1', 'p', 'script'):
            self._capture = None
        elif tag == 'nav':
            self._in_nav = False
        elif tag == 'span':
            self._in_hidden = False
        elif tag == 'a' and self._link is not None:
            self._link_list.append(self._link)
            self._link = None

    def handle_data(self, data):
        if self._capture == 'title':
            self.title += data
        elif self._capture == 'h1':
            self.h1s[-1] += data
        elif self._capture == 'subheading' and not self._in_hidden:
            self.subheadings[-1] += data
        elif self._capture == 'script':
            self.scripts[-1] += data
        if self._link is not None:
            self._link['text'] += data


def parse(html):
    parser = ErrorPageParser()
    parser.feed(html)
    return parser


def raise_permission_denied(request):
    raise PermissionDenied


def raise_not_authorized(request):
    raise horizon_exceptions.NotAuthorized


def raise_error(request):
    raise RuntimeError('boom')


urlpatterns = [
    path('forbidden/', raise_permission_denied),
    path('not-authorized/', raise_not_authorized),
    path('broken/', raise_error),
]


def theme_templates():
    """Test TEMPLATES with the Nectar theme's templates searched first."""
    templates = copy.deepcopy(settings.TEMPLATES)
    templates[0]['DIRS'] = [THEME_TEMPLATES] + templates[0]['DIRS']
    return templates


class ErrorPageAssertions:
    def assertErrorPage(self, html, code):
        """Assert html is the complete error page for the given code."""
        title, heading, subheading, actions, inline_links = PAGES[code]
        page = parse(html)

        self.assertEqual(f'{title} | ARDC Nectar Research Cloud', page.title)
        self.assertEqual([heading], page.h1s)
        self.assertEqual([subheading], page.subheadings)

        self.assertEqual(
            [{'class': 'error-actions', 'aria-label': 'Error page actions'}],
            page.navs,
        )
        self.assertActions(page.links, actions)
        # The only link outside the actions is the one in the 500 text.
        self.assertEqual(list(inline_links), page.other_links)
        for link in page.links + page.other_links:
            self.assertNotIn('hidden', link)
            self.assertFalse(link['before_h1'], link)

        self.assertBackScript(page)
        self.assertButtonStyles(html)
        self.assertInlineLinkStyles(html)
        self.assertTokensInUse(html)

        self.assertEqual(
            [
                {
                    'id': f'err{code}',
                    'xmlns': 'http://www.w3.org/2000/svg',
                    'viewbox': '0 0 1000 815',
                    'aria-hidden': 'true',
                    'focusable': 'false',
                }
            ],
            page.svgs,
        )
        # The drifting clouds move past the drawing's edge; a clipped svg
        # cuts them off.
        graphic = css_rules(page_stylesheet(html))['.error-graphic svg']
        self.assertEqual('visible', graphic['overflow'])
        for other in set(PAGES) - {code}:
            self.assertNotIn(f'err{other}', html)

        declarations = reduced_motion_declarations(html, code)
        expected = STILL_FRAME_COMMON + STILL_FRAME_RULES[code]
        for selector, prop, value in expected:
            self.assertEqual(
                value, declarations.get((selector, prop)), (selector, prop)
            )

        self.assertNotIn('c2pa', html)
        self.assertNotIn('aria-labelledby', html)
        # The page stylesheet is inlined exactly once.
        self.assertEqual(1, html.count('.error-page {'))
        for syntax in ('{{', '{%', '{#'):
            self.assertNotIn(syntax, html)

    def assertActions(self, links, actions):
        """The actions are the expected buttons, in order, and only the
        first carries the script's hook.
        """
        self.assertEqual(
            list(actions),
            [
                (link['text'].replace(NEW_TAB_HINT, ''), link['href'])
                for link in links
            ],
        )
        self.assertEqual(
            list(BUTTON_CLASSES), [link['class'] for link in links]
        )
        self.assertEqual(
            [True] + [False] * (len(links) - 1),
            [BACK_HOOK in link for link in links],
        )
        for link in links:
            if link['href'].startswith('https://'):
                self.assertEqual('_blank', link['target'])
                self.assertEqual('noopener', link['rel'])
                self.assertTrue(link['text'].endswith(NEW_TAB_HINT))
            else:
                self.assertNotIn('target', link)
                self.assertNotIn(NEW_TAB_HINT, link['text'])

    def assertBackScript(self, page):
        """One inline script; it finds the first action by the hook the
        markup carries and gives it the label and class the styles expect.
        The server itself never renders "Go back".
        """
        self.assertEqual(1, len(page.scripts))
        script = page.scripts[0]
        hooks = re.findall(r"querySelector\('\[([\w-]+)\]'\)", script)
        self.assertEqual([BACK_HOOK], hooks)
        self.assertIn('document.referrer', script)
        self.assertIn("textContent = 'Go back'", script)
        self.assertIn("classList.add('btn-back')", script)
        for link in page.links + page.other_links:
            self.assertNotIn('Go back', link['text'])

    def assertButtonStyles(self, html):
        """Every button class has rules, chevrons sit where the theme puts
        them, and "Go back" changes only its chevrons.
        """
        rules = css_rules(page_stylesheet(html))
        for selector in ('.btn-primary', '.btn-default'):
            self.assertIn(selector, rules)
        self.assertNotIn('btn-link', html)
        self.assertNotIn('btn-outline', html)
        self.assertEqual(
            CHEVRON_SELECTORS,
            {
                selector
                for selector in rules
                if 'border-top' in rules[selector]
            },
        )

        # No hover, focus or colour rule of its own: "Go back" keeps the
        # width and the colours of .btn-primary.
        self.assertEqual(
            {'.btn-back::before', '.btn-back::after'},
            {
                selector
                for selector in rules
                if selector.startswith('.btn-back')
            },
        )
        self.assertEqual(
            'rotate(-135deg)', rules['.btn-back::before']['transform']
        )
        self.assertEqual(
            'var(--chevron-gap)', rules['.btn-back::before']['margin-right']
        )
        self.assertEqual({'content': 'none'}, rules['.btn-back::after'])

        self.assertEqual('var(--space-m)', rules['.error-actions']['gap'])

    def assertInlineLinkStyles(self, html):
        """Links in the text look like the theme's global link and share the
        buttons' focus ring.
        """
        rules = css_rules(page_stylesheet(html))
        for token, value in LINK_TOKENS.items():
            self.assertEqual(value, rules[':root'][token], token)
        self.assertEqual(
            {'color': 'var(--purple)', 'text-decoration': 'underline'},
            rules['.error-subheading a'],
        )
        self.assertEqual(
            {'color': 'var(--text)', 'text-decoration-color': 'var(--blue)'},
            rules['.error-subheading a:hover'],
        )
        self.assertEqual(
            {
                'outline': 'var(--focus-ring)',
                'outline-offset': 'var(--focus-offset)',
            },
            rules['.error-subheading a:focus-visible'],
        )
        self.assertEqual(
            rules['.btn:focus-visible'],
            rules['.error-subheading a:focus-visible'],
        )

    def assertTokensInUse(self, html):
        """Every custom property defined in :root is used, and every one
        used is defined there.
        """
        css = page_stylesheet(html)
        defined = {
            name for name in css_rules(css)[':root'] if name.startswith('--')
        }
        used = set(re.findall(r'var\((--[\w-]+)', css))
        self.assertEqual(defined, used)


@test.override_settings(
    ROOT_URLCONF=__name__, TEMPLATES=theme_templates(), DEBUG=False
)
class ErrorPageResponseTests(ErrorPageAssertions, test.SimpleTestCase):
    """Each error reaches its page through Django's or Horizon's handlers."""

    def setUp(self):
        super().setUp()
        self.client = test_client.Client(raise_request_exception=False)

    def get(self, url, level):
        """GET url, expecting Django to log the error response at level."""
        with self.assertLogs('django.request', level):
            return self.client.get(url)

    def test_404_for_unknown_url(self):
        response = self.get('/no-such-page/', 'WARNING')
        self.assertEqual(404, response.status_code)
        self.assertErrorPage(response.content.decode(), '404')

    def test_403_for_permission_denied(self):
        response = self.get('/forbidden/', 'WARNING')
        self.assertEqual(403, response.status_code)
        self.assertErrorPage(response.content.decode(), '403')

    def test_403_for_horizon_not_authorized(self):
        response = self.get('/not-authorized/', 'WARNING')
        self.assertEqual(403, response.status_code)
        self.assertErrorPage(response.content.decode(), '403')

    def test_500_for_unhandled_exception(self):
        response = self.get('/broken/', 'ERROR')
        self.assertEqual(500, response.status_code)
        self.assertErrorPage(response.content.decode(), '500')

    def test_500_handler_without_request_context(self):
        request = test.RequestFactory().get('/')
        response = defaults.server_error(request)
        self.assertEqual(500, response.status_code)
        self.assertErrorPage(response.content.decode(), '500')


@test.override_settings(TEMPLATES=theme_templates())
class ErrorPageTemplateTests(ErrorPageAssertions, test.SimpleTestCase):
    """Every page renders whole from an empty context, with no request."""

    def test_each_page_renders_without_context(self):
        for code in PAGES:
            with self.subTest(code=code):
                self.assertErrorPage(render_to_string(f'{code}.html'), code)

    def test_not_authorized_matches_403(self):
        self.assertEqual(
            render_to_string('403.html'),
            render_to_string('not_authorized.html'),
        )

    def test_outer_context_cannot_change_links(self):
        # Each page passes its own variant to every button include, and the
        # link in the 500 text takes nothing from the context.
        for code in PAGES:
            with self.subTest(code=code):
                html = render_to_string(
                    f'{code}.html', {'variant': 'btn-danger'}
                )
                self.assertErrorPage(html, code)

    def test_favicon_uses_theme_static_path(self):
        # The 500 page carries its favicon inline; see Plain500PageTests.
        for code in ('403', '404'):
            with self.subTest(code=code):
                self.assertIn(STATIC_FAVICON, render_to_string(f'{code}.html'))


class Plain500PageTests(test.SimpleTestCase):
    """The saved 500 page needs nothing but itself, and is exactly what its
    source renders to.
    """

    def setUp(self):
        super().setUp()
        with open(PLAIN_500, encoding='utf-8') as page:
            self.page = page.read()

    def test_has_no_template_syntax(self):
        for syntax in ('{%', '{{', '{#'):
            with self.subTest(syntax=syntax):
                self.assertNotIn(syntax, self.page)

    def test_served_with_no_other_template_reachable(self):
        backend = 'django.template.backends.django.DjangoTemplates'
        with tempfile.TemporaryDirectory() as alone:
            shutil.copy(PLAIN_500, alone)
            templates = [{'BACKEND': backend, 'DIRS': [alone]}]
            with self.settings(TEMPLATES=templates):
                # The layout and the partials really are out of reach.
                with self.assertRaises(TemplateDoesNotExist):
                    get_template('errors/base.html')
                request = test.RequestFactory().get('/')
                response = defaults.server_error(request)
        self.assertEqual(500, response.status_code)
        self.assertEqual(self.page, response.content.decode())

    def test_matches_a_fresh_render_of_its_source(self):
        fresh = error_pages.render_plain_page(
            THEME_TEMPLATES, error_pages.PAGE_500_SOURCE
        )
        self.assertEqual(
            fresh,
            self.page,
            f'{PLAIN_500} is out of date with its source, '
            f'{error_pages.PAGE_500_SOURCE}. Refresh it by running: '
            f'{sys.executable} {REFRESH_SCRIPT}',
        )

    def test_favicon_is_the_theme_favicon_inline(self):
        icons = re.findall(
            r'<link rel="icon" href="data:image/png;base64,([\w+/=]+)">',
            self.page,
        )
        self.assertEqual(1, len(icons))
        self.assertEqual(1, self.page.count('rel="icon"'))
        self.assertNotIn('/static/', self.page)
        with open(THEME_FAVICON, 'rb') as favicon:
            theme_favicon = favicon.read()
        # The theme's favicon.ico holds PNG data, hence image/png.
        self.assertTrue(theme_favicon.startswith(PNG_SIGNATURE))
        self.assertEqual(theme_favicon, base64.b64decode(icons[0]))


class RenderPlainPageTests(test.SimpleTestCase):
    """render_plain_page renders from its own directory only and tidies the
    text for the trailing-whitespace hook.
    """

    def render(self, files, name='page.html'):
        """Write files ({name: text}) to a fresh directory and render name
        from it.
        """
        with tempfile.TemporaryDirectory() as templates:
            for file_name, text in files.items():
                with open(
                    os.path.join(templates, file_name), 'w', encoding='utf-8'
                ) as template:
                    template.write(text)
            return error_pages.render_plain_page(templates, name)

    def test_tidies_whitespace(self):
        page = self.render(
            {'page.html': '\n \n<p>  \n\n\t<b>{{ missing }}</b>\t\n\n\n'}
        )
        self.assertEqual('<p>\n\n\t<b></b>\n', page)

    def test_adds_the_final_newline(self):
        self.assertEqual('<p></p>\n', self.render({'page.html': '<p></p>'}))

    def test_fills_blocks_of_a_layout_that_loads_static(self):
        layout = (
            '{% load static %}'
            '<i>{% block icon %}{% static "x.png" %}{% endblock %}</i>'
        )
        page = '{% extends "layout.html" %}{% block icon %}a{% endblock %}'
        self.assertEqual(
            '<i>a</i>\n',
            self.render({'layout.html': layout, 'page.html': page}),
        )

    @test.override_settings(TEMPLATES=theme_templates())
    def test_ignores_the_configured_template_dirs(self):
        with self.assertRaises(TemplateDoesNotExist):
            self.render({'page.html': '{% extends "errors/base.html" %}'})


def theme_loader_templates():
    """Test TEMPLATES with Horizon's theme loader first, as in production."""
    templates = copy.deepcopy(settings.TEMPLATES)
    loaders = templates[0]['OPTIONS']['loaders']
    templates[0]['OPTIONS']['loaders'] = [
        'horizon.themes.ThemeTemplateLoader'
    ] + loaders
    return templates


# The theme path is absolute, so the loader's join with ROOT_PATH keeps it
# and no themes/nectar symlink is needed.
@test.override_settings(
    TEMPLATES=theme_loader_templates(),
    AVAILABLE_THEMES=[('nectar', 'Nectar', THEME_DIR)],
    SELECTABLE_THEMES=[('nectar', 'Nectar', THEME_DIR)],
    DEFAULT_THEME='nectar',
)
class ThemeTemplateLoaderTests(ErrorPageAssertions, test.SimpleTestCase):
    """Horizon's theme loader serves the theme's pages over core ones."""

    def test_error_pages_come_from_the_theme(self):
        names = ('403.html', '404.html', '500.html', 'not_authorized.html')
        for name in names:
            with self.subTest(name=name):
                self.assertEqual(
                    os.path.join(THEME_TEMPLATES, name),
                    get_template(name).origin.name,
                )

    def test_not_authorized_renders_the_403_page(self):
        self.assertErrorPage(render_to_string('not_authorized.html'), '403')
