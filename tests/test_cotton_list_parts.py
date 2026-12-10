"""Shared list parts from the Shopping List: link tabs, Add Field, Section Header, Empty State,
and the dialog's phone sheet."""

from django import forms
from django.template import engines
from django_cotton.compiler_regex import CottonCompiler

ATTACK = '"x" onfocus="alert(1)"'


def render(markup: str, **context) -> str:
    template = engines["django"].from_string(CottonCompiler().process(markup))
    return template.render(context)


class AddForm(forms.Form):
    name = forms.CharField(label="Add an item", max_length=120)


def test_link_tabs_are_a_nav_with_the_current_page_marked():
    html = render(
        '<c-segmented-tabs label="Cook days" links>'
        '<c-segmented-tab href="/a/" checked="1">This week</c-segmented-tab>'
        '<c-segmented-tab href="/b/" checked="">Next week</c-segmented-tab>'
        "</c-segmented-tabs>"
    )
    assert html.strip().startswith("<nav") and 'aria-label="Cook days"' in html
    assert "radiogroup" not in html and "<input" not in html
    assert '<a class="segmented__option" href="/a/" aria-current="page"' in html
    assert '<a class="segmented__option" href="/b/" >' in html


def test_radio_tabs_still_render_as_before():
    html = render(
        '<c-segmented-tabs label="Units">'
        '<c-segmented-tab name="units" value="us" checked="1">US</c-segmented-tab>'
        "</c-segmented-tabs>"
    )
    assert 'role="radiogroup"' in html
    assert '<input type="radio" name="units" value="us" checked' in html


def test_add_field_binds_a_field_and_keeps_the_text_after_an_error():
    form = AddForm({"name": ATTACK + "x" * 200})
    assert not form.is_valid()
    html = render(
        '<c-add-field :field="form.name" button_label="Add item" placeholder="Add an item" />',
        form=form,
    )
    assert '<label class="visually-hidden" for="id_name">Add an item</label>' in html
    assert 'maxlength="120"' in html and " required" in html
    assert 'aria-invalid="true"' in html and "add-field__control is-invalid" in html
    assert 'value="&quot;x&quot; onfocus=&quot;alert(1)&quot;' in html
    assert 'aria-label="Add item"' in html and 'type="submit"' in html


def test_add_field_without_errors_has_no_value():
    html = render('<c-add-field :field="form.name" />', form=AddForm())
    assert "value=" not in html.split("<input", 1)[1].split(">", 1)[0]
    assert "is-invalid" not in html


def test_section_header_escapes_the_title_and_shows_an_action():
    html = render(
        '<c-section-header title="{{ v }}" id="g">'
        '<button type="button">Clear bought</button></c-section-header>',
        v=ATTACK,
    )
    assert "onfocus=&quot;" in html and 'onfocus="' not in html
    assert 'id="g"' in html and "section-header__action" in html
    assert "section-header__action" not in render('<c-section-header title="Produce" />')


def test_empty_state_has_icon_title_body_and_actions():
    html = render(
        '<c-empty-state icon="shopping-basket" title="Nothing to buy yet">'
        "Put a plan on the calendar."
        '<c-slot name="actions"><a href="/">Plan</a></c-slot></c-empty-state>'
    )
    assert "lucide.svg#shopping-basket" in html
    assert '<h2 class="state__title">Nothing to buy yet</h2>' in html
    assert '<p class="state__body">Put a plan on the calendar.</p>' in html
    assert '<div class="state__actions"><a href="/">Plan</a></div>' in html


def test_dialog_sheet_adds_a_grabber_and_close_button():
    sheet = render('<c-dialog id="d" title="Add an item" sheet>Body</c-dialog>')
    assert "dialog--sheet" in sheet and "dialog__grabber" in sheet
    assert 'class="dialog__close" data-bs-dismiss="modal" aria-label="Close"' in sheet
    plain = render('<c-dialog id="d" title="Remove?">Body</c-dialog>')
    assert "dialog--sheet" not in plain and "dialog__close" not in plain
