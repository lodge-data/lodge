from backend.modules.ontology.stress_fixture.semantic.frames import (
    author_rows_dataframe,
    fact_rows_dataframe,
    publication_rows_dataframe,
)


def test_semantic_stress_dataframe_builders_preserve_deterministic_keys() -> None:
    authors = author_rows_dataframe(3)
    publications = publication_rows_dataframe(2)
    facts = fact_rows_dataframe(fact_rows=5, author_rows=3, publication_rows=2)

    assert authors.to_dict(orient="records") == [
        {
            "orcid": "0000-0000-0000-0001",
            "display_name": "Semantic Researcher 00000001",
            "author_group": 1,
        },
        {
            "orcid": "0000-0000-0000-0002",
            "display_name": "Semantic Researcher 00000002",
            "author_group": 2,
        },
        {
            "orcid": "0000-0000-0000-0003",
            "display_name": "Semantic Researcher 00000003",
            "author_group": 3,
        },
    ]
    assert publications[["doi", "publication_group"]].to_dict(orient="records") == [
        {"doi": "10.7300/lodge-stress.1", "publication_group": 1},
        {"doi": "10.7300/lodge-stress.2", "publication_group": 2},
    ]
    assert facts[["fact_key", "author_orcid", "publication_doi"]].to_dict(
        orient="records"
    ) == [
        {
            "fact_key": "semantic-fact-1",
            "author_orcid": "0000-0000-0000-0001",
            "publication_doi": "10.7300/lodge-stress.1",
        },
        {
            "fact_key": "semantic-fact-2",
            "author_orcid": "0000-0000-0000-0002",
            "publication_doi": "10.7300/lodge-stress.2",
        },
        {
            "fact_key": "semantic-fact-3",
            "author_orcid": "0000-0000-0000-0003",
            "publication_doi": "10.7300/lodge-stress.1",
        },
        {
            "fact_key": "semantic-fact-4",
            "author_orcid": "0000-0000-0000-0001",
            "publication_doi": "10.7300/lodge-stress.2",
        },
        {
            "fact_key": "semantic-fact-5",
            "author_orcid": "0000-0000-0000-0002",
            "publication_doi": "10.7300/lodge-stress.1",
        },
    ]
