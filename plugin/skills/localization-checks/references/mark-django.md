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

- Text becomes `{% t "<text>" %}`, the text exactly:
  - `<h1>Checkout</h1>` → `<h1>{% t "Checkout" %}</h1>`
  - `<button>Pay now</button>` → `<button>{% t "Pay now" %}</button>`
- Inside an attribute, the tag uses the other quote: `placeholder="Card number"` → `placeholder="{% t 'Card number' %}"`.
- Text that holds the quote the tag needs (both quotes in body text; either quote inside an attribute) uses the tag's block form, which takes the text as written: `title="See today's routes"` → `title="{% t %}See today's routes{% endt %}"`.
- Add `{% load transifex %}` once per template: after `{% extends … %}` when there is one, else as the first line. Not when the template already loads it.

## Python

Choose the function by where the string is and what it holds:

| Where | Text without `& < > " '` | Text with any of them |
| --- | --- | --- |
| Inside a function or method body | `t("…")` | `ut("…")` |
| At module or class level (a form field label, a model field's `verbose_name`, a constant) | `lazyt("…")` | `lazyt("…", _escape=False)` |

- `t` and `lazyt` escape `& < > " '` in the rendered text; `ut` and `_escape=False` don't, so text that holds those characters stays as written.
- The literal keeps its prefix and quotes: `messages.success(request, "Your order was placed.")` → `messages.success(request, t("Your order was placed."))`; `forms.CharField(label="Full name")` at class level → `forms.CharField(label=lazyt("Full name"))`.
- Import after the file's last import, only the names the file uses: `from transifex.native.django import t, ut, lazyt`.

## Strings with variables

Only when the developer said yes to the string. The text becomes an ICU message with named placeholders:

- Template: `{% t "Hello {name}" name=user.name %}`. A value may have filters: `{% t "Due {due}" due=order.due|date:"SHORT" %}`.
- Python: `t("Hello {name}", name=user.name)`.

A literal `{` or `}` in the text is written `'{'` or `'}'`.

## INSTALLED_APPS

The SDK needs `"transifex.native.django",` in the settings module's `INSTALLED_APPS`:

- Add it after the last entry of the module-level list or tuple literal, with that entry's indentation, adding the comma the last entry lacks.
- A one-line literal is rewritten on its line: `INSTALLED_APPS = ["store"]` → `INSTALLED_APPS = ["store", "transifex.native.django"]`.
- Not when the entry already appears in any module-level `INSTALLED_APPS` statement: Django refuses a duplicate app.
- When `INSTALLED_APPS` isn't a literal (built from other lists or a function), change nothing and give the line to add by hand.

The token and secret settings are the credentials step's, never the marking's.

## Not marked

- A string already inside `{% t %}`, `{% ut %}`, `t(…)`, `ut(…)`, `lazyt(…)`, or Django's own `gettext`, `_(…)` or `{% translate %}`.
- An f-string, a `%` or `.format()` string, or a concatenation, unless the developer said yes to it.
- A string in a file that holds a literal Transifex credential.
- A sentence with an inline element inside it ("text around an element"): never split into fragments; "not marked", with the hint "mark the whole sentence by hand".

## An existing setup

Report each part that exists and add only the missing ones.

| Part | Exists when |
| --- | --- |
| Package declared | `transifex-python` in `requirements*.txt`, `pyproject.toml` or `Pipfile` |
| Package installed | a `transifex` folder in the `site-packages` of a `.venv`, `venv` or `env` folder |
| The app | `transifex.native.django` in a module-level `INSTALLED_APPS` |
| A template ready | it has `{% load transifex %}` |
| A string marked | its text is already in `{% t %}` or `{% ut %}`, or its literal inside `t(`, `ut(` or `lazyt(` imported from `transifex.native.django` |
