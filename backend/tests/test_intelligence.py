import pytest
from app.intelligence import DocumentIntelligence

def test_classifier_returns_known_category():
    model = DocumentIntelligence()
    result = model.classify("Межевой план", "кадастровый учет и границы земельного участка")
    assert result in model.classifier.classes_

def test_search_ranks_matching_document_first():
    model = DocumentIntelligence()
    docs = [{"id": 1, "title": "Межевой план", "text": "границы кадастрового участка"}, {"id": 2, "title": "Топографический план", "text": "рельеф высоты местности"}]
    assert model.search(docs, "кадастровые границы участка")[0]["id"] == 1
