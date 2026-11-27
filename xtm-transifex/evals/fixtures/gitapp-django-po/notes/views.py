from django.shortcuts import render
from django.utils.translation import gettext as _
from django.utils.translation import ngettext


def home(request):
    return render(request, "home.html", {"title": _("Trail Notes")})


def note_form(request):
    return render(request, "note_form.html", {"submit": _("Add a note")})


def note_count(request, count):
    message = ngettext("You have %(count)d note.", "You have %(count)d notes.", count) % {"count": count}
    return render(request, "count.html", {"message": message})
