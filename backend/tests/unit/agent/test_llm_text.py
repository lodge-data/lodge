from backend.core.llm.text import StreamingThinkTagStripper, strip_think_tags


def test_strip_think_tags_removes_closed_and_unclosed_blocks() -> None:
    assert strip_think_tags("<think>plan</think>Done") == "Done"
    assert strip_think_tags("Visible <think>unfinished") == "Visible"


def test_streaming_think_stripper_holds_split_tags() -> None:
    stripper = StreamingThinkTagStripper()

    assert stripper.push("<thi") == ""
    assert stripper.push("nk>private") == ""
    assert stripper.had_think_tag is True
    assert stripper.push("</thi") == ""
    assert stripper.push("nk> visible") == "visible"
    assert stripper.flush() == ""


def test_streaming_think_stripper_treats_reopened_think_as_same_block() -> None:
    stripper = StreamingThinkTagStripper()

    assert stripper.push("<think>first <think>second</think>Done") == "Done"


def test_streaming_think_stripper_preserves_non_tag_angle_text() -> None:
    stripper = StreamingThinkTagStripper()

    assert stripper.push("2 < 3 and ") == "2 < 3 and "
    assert stripper.push("see <thi") == "see "
    assert stripper.push("s is visible") == "<this is visible"
    assert stripper.flush() == ""
