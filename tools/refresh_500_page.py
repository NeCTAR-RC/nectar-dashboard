"""Rewrite theme/templates/500.html from errors/500_source.html.

The refresh-500-page pre-commit hook runs it when the 500 source, anything
in errors/ or the code that renders them is part of a commit, so with
pre-commit installed there is nothing to remember. To run it by hand, use a
Python that has Django and this package installed, for example the tox
environment's: .tox/py312/bin/python tools/refresh_500_page.py
The working directory does not matter. Commit the rewritten 500.html with
the change that caused it.
"""

import os

from nectar_dashboard import error_pages

TEMPLATES_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), '..', 'theme', 'templates')
)


def main():
    page = error_pages.render_plain_page(
        TEMPLATES_DIR, error_pages.PAGE_500_SOURCE
    )
    path = os.path.join(TEMPLATES_DIR, error_pages.PAGE_500)
    with open(path, 'w', encoding='utf-8', newline='\n') as output:
        output.write(page)
    print(f'Wrote {path}')


if __name__ == '__main__':
    main()
