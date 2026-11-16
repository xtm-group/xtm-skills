# Marking with the Transifex Native SDK: Django

How to mark hard-coded strings in a Django project, in templates and in Python. Read only this file for a Django project.

Contents:
- [Package](#package)
- [Templates](#templates)
- [Python](#python)
- [Strings with variables](#strings-with-variables)
- [INSTALLED_APPS](#installed_apps)
- [Not marked](#not-marked)
- [An existing setup](#an-existing-setup)

## Package

`transifex-python`. The package manager adds it after its own question, never in the marking diff. With pip and a `requirements.txt`, that question also holds the line `transifex-python>=3,<4`.

## Templates

- Text becomes `{% t "<text>" %}`, the text exactly; text that holds an HTML entity or `&` uses `{% ut "<text>" %}`, since `t` escapes it again:
  - `<h1>Checkout</h1>` → `<h1>{% t "Checkout" %}</h1>`
  - `<button>Pay now</button>` → `<button>{% t "Pay now" %}</button>`
- An inline tag stays on one line: Django leaves a tag that spans lines unparsed and shows it on the page. Text that spans lines uses the block form, which takes it as written: `{% t %}Your order ships in two days and` on one line, `arrives by Friday.{% endt %}` on the next.
- Inside an attribute, the tag uses the other quote: `placeholder="Card number"` → `placeholder="{% t 'Card number' %}"`.
- Text that holds the quote the tag needs (both quotes in body text; either quote inside an attribute) uses the tag's block form, which takes the text as written: `title="See today's routes"` → `title="{% t %}See today's routes{% endt %}"`.
- Add `{% load transifex %}` once per template: after `{% extends … %}` when there is one, else as the first line. Not when the template already loads it.

## Python

Choose the function by where the string is:

| Where | Function |
| --- | --- |
| Inside a function or method body | `ut("…")` |
| At module or class level (a form field label, a model field's `verbose_name`, a constant) | `lazyt("…", _escape=False)` |

- Django escapes these where it renders them (`{{ }}`, form labels, messages). `t` and `lazyt` without `_escape=False` return the text already escaped, so a translation's `'` shows as `&#x27;`. Keep `t` only inside `mark_safe(…)` around text with no markup.
- The literal keeps its prefix and quotes: `messages.success(request, "Your order was placed.")` → `messages.success(request, ut("Your order was placed."))`; `forms.CharField(label="Full name")` at class level → `forms.CharField(label=lazyt("Full name", _escape=False))`.
- Import after the file's last import, only the names the file uses: `from transifex.native.django import ut, lazyt`.

## Strings with variables

Only when the developer said yes to the string. The text becomes an ICU message with named placeholders:

- Template: `{% t "Hello {name}" name=user.name %}`. A value keeps its filters: `{% t "Due {due}" due=order.due|date:"SHORT_DATE_FORMAT" %}`.
- Python: `ut("Hello {name}", name=user.name)`.

## INSTALLED_APPS

The SDK needs `"transifex.native.django",` in the settings module's `INSTALLED_APPS`. The settings module is the one `DJANGO_SETTINGS_MODULE` names in `manage.py`. When `wsgi.py` or `asgi.py` names another module, or that module star-imports another settings module (`from .base import *`), change nothing and give the line to add by hand, naming the modules found. Otherwise:

- Add it after the last entry of the module-level list or tuple literal, with that entry's indentation, adding the comma the last entry lacks.
- A one-line literal is rewritten on its line: `INSTALLED_APPS = ["store"]` → `INSTALLED_APPS = ["store", "transifex.native.django"]`.
- Not when the entry already appears in any module-level `INSTALLED_APPS` statement: Django refuses a duplicate app.
- When `INSTALLED_APPS` isn't a literal (built from other lists or a function), change nothing and give the line to add by hand.

The token and secret settings are the credentials step's, never the marking's.

## Not marked

- A string already inside `{% t %}`, `{% ut %}`, `t(…)`, `ut(…)`, `lazyt(…)`, or Django's own `{% trans %}`, `{% translate %}`, the text between `{% blocktrans %}`/`{% blocktranslate %}` and its end tag, or the argument of `_`, `gettext`, `gettext_lazy`, `ngettext*`, `pgettext*` or `npgettext*`.
- An f-string, a `%` or `.format()` string, or a concatenation, unless the developer said yes to it.
- Text that holds a literal `{` or `}` (not a placeholder): the SDK's message parser has no escape for a brace, so even `'{'` renders "ERROR". "Not marked", with the reason "holds a literal brace".
- A string in a `.js`, `.jsx`, `.ts` or `.tsx` file, or in an `.html` file that isn't a Django template: "not marked", with the reason "the Django SDK marks templates and Python only".

## An existing setup

Report each part that exists and add only the missing ones.

| Part | Exists when |
| --- | --- |
| Package declared | `transifex-python` in `requirements*.txt`, `pyproject.toml` or `Pipfile` |
| Package installed | a `transifex` folder in the `site-packages` of a `.venv`, `venv` or `env` folder |
| The app | `transifex.native.django` in a module-level `INSTALLED_APPS` |
| A template ready | it has `{% load transifex %}` |
| A string marked | its text is already in `{% t %}` or `{% ut %}`, or its literal inside `t(`, `ut(` or `lazyt(` imported from `transifex.native.django` |
