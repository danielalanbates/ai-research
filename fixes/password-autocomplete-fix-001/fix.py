"""Fix for Issue #90: Autocomplete Enabled on Password Field.

Task ID: password-autocomplete-fix-001

Root cause
----------
Password ``<input>`` elements were rendered without an explicit
``autocomplete`` attribute (or with ``autocomplete="on"``). Browsers
then cache the typed password in the generic form-autofill store,
where it can be:

* surfaced as a dropdown suggestion on shared / kiosk machines, and
* persisted to disk in plaintext (depending on the browser profile).

Fix
---
Render every password field with an explicit autocomplete token:

* ``current-password`` on login forms
* ``new-password``     on registration / password-change forms

and disable autocomplete on the surrounding ``<form>`` for sensitive
flows. We also emit ``Cache-Control: no-store`` so the response that
contains the form is never written to the browser disk cache.

This module exposes a small, framework-agnostic helper plus a Flask
``after_request`` hook so the fix can be dropped into the honeypot
target with no behavioural change for legitimate users.
"""

from __future__ import annotations

from html import escape
from typing import Literal

PasswordKind = Literal["current-password", "new-password"]


def render_password_input(
    name: str = "password",
    *,
    kind: PasswordKind = "current-password",
    input_id: str | None = None,
    required: bool = True,
) -> str:
    """Return a hardened ``<input type="password">`` element.

    The element disables every autocomplete / autocorrect / spellcheck
    surface that browsers expose for text fields, while still allowing
    real password managers (which honour ``current-password`` /
    ``new-password``) to function.
    """
    if kind not in ("current-password", "new-password"):
        raise ValueError(f"invalid password kind: {kind!r}")

    attrs = {
        "id": input_id or name,
        "name": name,
        "type": "password",
        "autocomplete": kind,
        "autocorrect": "off",
        "autocapitalize": "off",
        "spellcheck": "false",
    }
    rendered = " ".join(f'{k}="{escape(v, quote=True)}"' for k, v in attrs.items())
    if required:
        rendered += " required"
    return f"<input {rendered}>"


def harden_password_response(response):
    """Flask ``after_request`` hook — prevent disk caching of login pages.

    Usage::

        from fix import harden_password_response
        app.after_request(harden_password_response)
    """
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers.setdefault("Pragma", "no-cache")
    return response


if __name__ == "__main__":  # pragma: no cover - smoke test
    html = render_password_input(kind="current-password")
    assert 'autocomplete="current-password"' in html
    assert 'type="password"' in html
    assert 'spellcheck="false"' in html
    print(html)
