"""Staff management pages; intentionally separate from Django admin views."""
from datetime import datetime
from functools import wraps

from django import forms
from django.contrib import admin
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from barters.models import BarterRequest, BarterSession
from .management_registry import SECTIONS, SECTION_MAP


def staff_only(view):
    @never_cache
    @login_required
    @wraps(view)
    def protected(request, *args, **kwargs):
        if not request.user.is_active or not request.user.is_staff:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return protected


def model_admin(section):
    return admin.site._registry[section.model]


def allowed_sections(request):
    return [section for section in SECTIONS if model_admin(section).has_view_permission(request)]


def context(request, **extra):
    return {"management_sections": allowed_sections(request), **extra}


def authorized_section(request, key):
    section = SECTION_MAP.get(key)
    if section is None:
        raise Http404
    if not model_admin(section).has_view_permission(request):
        raise PermissionDenied
    return section


def records(request, section):
    # Reuse existing admin queryset restrictions and avoid relationship N+1s.
    queryset = model_admin(section).get_queryset(request)
    if section.related:
        queryset = queryset.select_related(*section.related)
    return queryset.order_by(*section.ordering)


LABELS = {
    "user__is_active": "Account active", "wallet__user": "Owner", "is_hidden": "Visibility",
    "is_active": "Active", "is_staff": "Staff", "is_superuser": "Superuser",
    "is_read": "Read", "settled_at": "Settled at", "text": "Written review",
}


def label(path):
    return LABELS.get(path, path.replace("__", " ").replace("_", " ").capitalize())


def cell(request, obj, path):
    for part in path.split("__"):
        if obj is None:
            break
        parent = obj
        obj = getattr(obj, part)
    value = obj
    kind = "text"
    tone = str(value).lower()
    if path == "profile_picture":
        value = "Uploaded" if value else "Not uploaded"
    elif isinstance(value, bool):
        tone = ("hidden" if value else "visible") if path == "is_hidden" else ("unread" if not value else "read") if path == "is_read" else "read"
        value = ("Hidden" if value else "Visible") if path == "is_hidden" else ("Yes" if value else "No")
        kind = "badge"
    elif isinstance(value, datetime):
        value = date_format(timezone.localtime(value), "M j, Y, H:i") + " " + str(timezone.get_current_timezone())
    elif value is None or value == "":
        value = "—"
    else:
        display = getattr(parent, f"get_{part}_display", None)
        if display:
            value = display()
            kind = "badge"
    url = None
    related = next((s for s in SECTIONS if isinstance(obj, s.model)), None)
    if related and related.key == "wallets":
        value = f"Wallet #{obj.pk}"
    if related and model_admin(related).has_view_permission(request):
        url = reverse("management:detail", args=[related.key, obj.pk])
    return {"label": label(path), "value": str(value), "kind": kind, "tone": tone, "url": url}


def row(request, section, obj):
    return {"pk": obj.pk, "url": reverse("management:detail", args=[section.key, obj.pk]),
            "cells": [cell(request, obj, path) for path in section.columns]}


def filter_form(section, data):
    fields = {"q": forms.CharField(required=False, max_length=120, label="Search",
                                  widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Search records or ID…"}))}
    for key, title, choices in section.filters:
        fields[key] = forms.ChoiceField(required=False, label=title, choices=(("", "All"), *choices),
                                       widget=forms.Select(attrs={"class": "form-select"}))
    return type("RecordFilters", (forms.Form,), fields)(data)


def filtered(queryset, section, values):
    term = values["q"]
    if term:
        query = Q()
        for field in section.search:
            query |= Q(**{f"{field}__icontains": term})
        if term.isdecimal() and len(term) <= 18:
            query |= Q(pk=int(term))
        queryset = queryset.filter(query)
    for key, _, _ in section.filters:
        value = values[key]
        if not value:
            continue
        if key == "visibility":
            lookup = {"is_hidden": value == "hidden"}
        elif key == "active":
            lookup = {"is_active" if section.key == "users" else "user__is_active": value == "active"}
        elif key == "role":
            lookup = {"is_superuser": True} if value == "superuser" else {"is_staff": value == "staff", "is_superuser": False}
        elif key == "settlement":
            lookup = {"settled_at__isnull": value == "unsettled"}
        elif key == "read":
            lookup = {"is_read": value == "read"}
        else:
            lookup = {key: value}
        queryset = queryset.filter(**lookup)
    return queryset


@staff_only
@require_GET
def overview(request):
    sections = allowed_sections(request)
    cards = []
    for section in sections:
        queryset = records(request, section)
        cards.append({"section": section, "count": queryset.count()})
    upcoming = []
    if SECTION_MAP["sessions"] in sections:
        upcoming = BarterSession.objects.filter(
            status=BarterSession.Status.CONFIRMED, scheduled_for__gt=timezone.now(),
            settled_at__isnull=True, barter_request__status=BarterRequest.Status.ACCEPTED,
        ).select_related("provider", "learner").order_by("scheduled_for", "pk")[:5]
    recent = []
    if SECTION_MAP["barters"] in sections:
        recent = BarterRequest.objects.select_related("sender", "recipient", "requested_skill").order_by("-created_at", "-pk")[:5]
    return render(request, "management/overview.html", context(request, cards=cards, upcoming=upcoming,
                  recent=recent, can_view_sessions=SECTION_MAP["sessions"] in sections,
                  can_view_barters=SECTION_MAP["barters"] in sections))


@staff_only
@require_GET
def record_list(request, section):
    section = authorized_section(request, section)
    form = filter_form(section, request.GET)
    valid = form.is_valid()
    queryset = filtered(records(request, section), section, form.cleaned_data) if valid else section.model.objects.none()
    page = Paginator(queryset, 25).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "management/list.html", context(
        request, section=section, filter_form=form, page=page,
        rows=[row(request, section, obj) for obj in page],
        columns=[label(path) for path in section.columns], query_string=params.urlencode(),
    ), status=200 if valid else 400)


def available_actions(request, section, obj):
    config = model_admin(section)
    if section.key in {"skills", "reviews"} and config.has_moderate_permission(request):
        return [("restore" if obj.is_hidden else "hide", "Restore public visibility" if obj.is_hidden else "Hide from public view")]
    if section.key == "users" and obj.pk != request.user.pk and config.has_change_permission(request, obj):
        return [("deactivate" if obj.is_active else "activate", "Deactivate account" if obj.is_active else "Activate account")]
    return []


def action_form(actions, data=None):
    return type("ManagementAction", (forms.Form,), {
        "action": forms.ChoiceField(choices=actions, label="Action", widget=forms.Select(attrs={"class": "form-select"})),
        "confirm": forms.BooleanField(label="I confirm this moderation action.", widget=forms.CheckboxInput(attrs={"class": "form-check-input"})),
    })(data)


def detail_response(request, section, obj, form=None, status=200):
    actions = available_actions(request, section, obj)
    return render(request, "management/detail.html", context(
        request, section=section, record=obj, fields=[cell(request, obj, p) for p in section.details],
        action_form=form if form is not None else action_form(actions) if actions else None,
    ), status=status)


@staff_only
@require_GET
def record_detail(request, section, pk):
    section = authorized_section(request, section)
    obj = get_object_or_404(records(request, section), pk=pk)
    return detail_response(request, section, obj)


@staff_only
@require_POST
def record_action(request, section, pk):
    section = authorized_section(request, section)
    obj = get_object_or_404(records(request, section), pk=pk)
    actions = available_actions(request, section, obj)
    if not actions:
        raise PermissionDenied
    form = action_form(actions, request.POST)
    if not form.is_valid():
        return detail_response(request, section, obj, form=form, status=400)
    # Delegate to the existing locked, permission-checked, audited operations.
    config = model_admin(section)
    handlers = {"hide": "hide_selected", "restore": "restore_selected",
                "activate": "activate_accounts", "deactivate": "deactivate_accounts"}
    getattr(config, handlers[form.cleaned_data["action"]])(request, section.model.objects.filter(pk=obj.pk))
    return redirect("management:detail", section=section.key, pk=obj.pk)
