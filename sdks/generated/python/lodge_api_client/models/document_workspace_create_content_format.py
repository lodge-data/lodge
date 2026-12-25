from enum import StrEnum


class DocumentWorkspaceCreateContentFormat(StrEnum):
    BLOCKNOTE_JSON = "blocknote_json"
    DOCX = "docx"
    MARKDOWN = "markdown"
    PLAIN_TEXT = "plain_text"
    TIPTAP_JSON = "tiptap_json"

    def __str__(self) -> str:
        return str(self.value)
