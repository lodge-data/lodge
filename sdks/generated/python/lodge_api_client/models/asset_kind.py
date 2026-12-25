from enum import StrEnum


class AssetKind(StrEnum):
    APP_WORKSPACE = "app_workspace"
    CONNECTOR = "connector"
    CONVERSATION = "conversation"
    DATATABLE = "datatable"
    DOCUMENT = "document"
    DOCUMENT_WORKSPACE = "document_workspace"
    ENTITY = "entity"
    FILE = "file"
    MODEL = "model"
    MODEL_STUDIO = "model_studio"
    NETWORK_GRAPH_PROJECTION = "network_graph_projection"
    NETWORK_MAPPING = "network_mapping"
    NETWORK_WORKSPACE = "network_workspace"
    ONTOLOGY_OPERATION = "ontology_operation"
    ONTOLOGY_STUDIO = "ontology_studio"
    ONTOLOGY_WORKSPACE = "ontology_workspace"
    PUBLISHED_DATASET = "published_dataset"
    RELATIONSHIP = "relationship"
    SPREADSHEET_WORKSPACE = "spreadsheet_workspace"
    TABULAR_ONTOLOGY_MAPPING = "tabular_ontology_mapping"
    TRANSFORM = "transform"
    VIDEO = "video"
    VIDEO_WORKSPACE = "video_workspace"
    WEB_CORPUS = "web_corpus"
    WORKFLOW_AUTOMATION = "workflow_automation"

    def __str__(self) -> str:
        return str(self.value)
