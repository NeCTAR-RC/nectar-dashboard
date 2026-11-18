"""Build the theme's plain 500 page from its template source.

Django serves theme/templates/500.html when something has already gone
wrong, and nothing catches an error raised while that page is put together.
So the committed 500.html is plain HTML that needs no templating: the
output of PAGE_500_SOURCE, rendered once by render_plain_page. The test
suite checks the two stay in step; tools/refresh_500_page.py rewrites the
saved page.

Nothing here runs while the dashboard serves requests.
"""

from django.template import Context
from django.template import Engine

# Template names, relative to the theme's templates directory.
PAGE_500 = '500.html'
PAGE_500_SOURCE = 'errors/500_source.html'


def render_plain_page(templates_dir, template_name):
    """Render template_name into the text of a plain page.

    The template is rendered with an empty context and no request, from the
    files in templates_dir only, with Django's built-in tags and the static
    tag library. The text is then tidied the way the repo's
    trailing-whitespace hook expects a saved file: no trailing whitespace on
    any line, no leading blank lines and exactly one final newline.
    """
    engine = Engine(
        dirs=[templates_dir],
        libraries={'static': 'django.templatetags.static'},
    )
    html = engine.get_template(template_name).render(Context())
    lines = [line.rstrip() for line in html.split('\n')]
    return '\n'.join(lines).strip('\n') + '\n'
