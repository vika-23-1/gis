from fastapi.testclient import TestClient
from app.main import app
from app.intelligence import DocumentIntelligence, rank_documents


def test_classifier_waits_for_real_labels():
    model = DocumentIntelligence()
    model.fit([("геодезическая сеть координаты", "Геодезия")])
    assert model.predict("координаты") == (None, 0.0)


def test_classifier_learns_labeled_examples():
    model = DocumentIntelligence()
    model.fit([("геодезическая сеть триангуляция", "Геодезия"), ("топографическая съемка рельеф", "Картография"), ("геодезические координаты пункта", "Геодезия"), ("карта высот и рельеф", "Картография")])
    assert model.predict("топографическая карта рельефа")[0] == "Картография"
    assert model.accuracy is not None


def test_health():
    with TestClient(app) as client:
        assert client.get("/api/health").json() == {"status": "ok"}
