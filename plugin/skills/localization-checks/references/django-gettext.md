# Django gettext

For Django apps that use Django's translation framework. The forms come from the Django translation documentation.

Step 3's `--framework` value: `django-gettext`.

## Already translated

Text in these forms is not a candidate:

- in templates, the `{% trans %}`, `{% translate %}`, `{% blocktrans %}` and `{% blocktranslate %}` tags and the text between a block tag and its end tag;
- in Python, the argument of a call to `_`, `gettext`, `gettext_lazy`, `ngettext`, `ngettext_lazy`, `pgettext`, `pgettext_lazy`, `npgettext` or `npgettext_lazy`.

## Forms the repo uses

Count each form per app with the host's file-search tool, one search per form, and keep the counts with the findings:

- `{% trans %}` or `{% translate %}` tag: `\{%\s*(trans|translate)\s`
- `{% blocktrans %}` or `{% blocktranslate %}` tag: `\{%\s*(blocktrans|blocktranslate)\b`
- `_` call: `\b_\(`
- `gettext` or `gettext_lazy` call: `\bgettext(_lazy)?\(`
- plural call, `ngettext` or `ngettext_lazy`: `\bngettext(_lazy)?\(`
- context call, `pgettext`, `pgettext_lazy`, `npgettext` or `npgettext_lazy`: `\bn?pgettext(_lazy)?\(`

## Wrapping forms

Forms come from the Django documentation, Translation, "Internationalization in Python code" and "in template code". Use `{% trans %}` and `{% blocktrans %}` when the repo uses only those.

- Template text: `{% translate "text" %}`; with variables `{% blocktranslate with name=expr %}Hello {{ name }}{% endblocktranslate %}` (it takes simple names only, so bind an expression with `with`). An attribute: `title="{% translate 'text' %}"`, using the quote the text lacks.
- A template that lacks it gets `{% load i18n %}`, after `{% extends %}` when there is one, else first.
- Python: `_("text")` in functions and views, with `from django.utils.translation import gettext as _`; in `models.py`, `forms.py` and at module or class level `gettext_lazy as _`. Use the alias the file already imports; another name when `_` is bound to something else in the file.
- Another meaning for a text the PO file already has: `pgettext("context", "text")` (`{% translate "text" context "context" %}` in templates), with the context's wording from the string's use.
- When the file already imports from `django.utils.translation`, add the name to that line; otherwise add one import line after the file's last import.

## Messages and entries

Messages live in the source locale file (`role` `source`, `locale/<source language>/LC_MESSAGES/django.po`), written directly in this change. A new entry goes before the obsolete `#~` entries, laid out like the others:

```
#, python-format
msgctxt "context"
msgid "Hello %(name)s"
msgstr ""
```

`msgctxt` only for a context; `#, python-format` only when the message has `%(name)s`; a `#:` reference line only when most entries carry one (follow them). `msgstr ""`, or the msgid when most entries repeat it. Escape the text for PO (`"`, `\`, newlines as `\n`).

New source file, the PO skeleton: `locale/<source language>/LC_MESSAGES/django.po` next to `manage.py`, `locale_files` format `PO` (leave `syntax` out; the script reads it from each entry's flags):

```
msgid ""
msgstr ""
"Language: <source language>\n"
"MIME-Version: 1.0\n"
"Content-Type: text/plain; charset=UTF-8\n"
"Content-Transfer-Encoding: 8bit\n"
"Plural-Forms: <formula>\n"
```

`<formula>` by source language, as Transifex has it: `en`, `de`, `nl`, `sv`: `nplurals=2; plural=(n != 1);`. `es`, `it`: `nplurals=3; plural=n == 1 ? 0 : n != 0 && n % 1000000 == 0 ? 1 : 2;`. `fr`, `pt`: `nplurals=3; plural=(n == 0 || n == 1) ? 0 : n != 0 && n % 1000000 == 0 ? 1 : 2;`. `ja`, `ko`, `zh`: `nplurals=1; plural=0;`. For any other language the formula comes from the developer's answer to the source-file question.

## Placeholders

A variable is `%(name)s` in the message of Python code (`_("Hello %(name)s") % {"name": name}`); in a template it is written `{{ name }}` inside `{% blocktranslate %}`, and the PO message holds `%(name)s`. A literal `%` in such a message is `%%`.

## Keys

A message's key is its msgid, the text itself, so there is no key convention and no no-convention line.

- The same msgid and the same `msgctxt` already in the source file: reuse it, add no entry, and say `(reuses existing key)`.
- The same msgid with another meaning (or an unclear one): a new entry with a `msgctxt`; never change the existing entry.
- Two items in a batch with the same text and context share one entry.
- Each new entry holds the string's source text with its placeholders. The check only tests that placeholders are well formed, so the preview shows them for the yes.

## Initialised

Not set up when the settings have `USE_I18N = False`, or the app has none of: a `django.po` file, `LOCALE_PATHS` in the settings, an import from `django.utils.translation`, `{% load i18n %}` (name what is missing). `LocaleMiddleware` isn't needed: an app may pick the language itself.

## Not wrapped

Unclear which source file holds the messages.

## Preview lines

Say, after the keys of the preview: "I added the entries to <source file> directly. To regenerate it from the code later, run `python manage.py makemessages -l <source language>`; I haven't run it." Never run the command.

When the batch creates the source file and the settings' `LOCALE_PATHS` doesn't list the `locale` folder that holds it, also say: "Add `<locale folder>` to `LOCALE_PATHS` in your settings; Django doesn't read it otherwise."
