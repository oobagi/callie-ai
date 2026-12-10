from planning.templatetags.prep import oneline


def test_oneline_drops_component_padding_but_keeps_typed_line_breaks_as_spaces():
    assert oneline("<b>carrot</b>\n,") == "<b>carrot</b>,"
    assert oneline("Rinse well.\nThen cook") == "Rinse well. Then cook"
