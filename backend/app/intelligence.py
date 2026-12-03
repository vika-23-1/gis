from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score
from sklearn.model_selection import train_test_split
from sklearn.metrics.pairwise import cosine_similarity
import numpy as np

CATEGORY_TRAINING_DATA = {
    "Топографическая съёмка": ["топографическая съемка высот рельефа контуры местности нивелирование тахеометрия", "план местности геодезическая съемка координаты высотные отметки"],
    "Кадастровые работы": ["кадастровый учет межевание земельный участок координаты границ росреестр", "межевой план границы кадастровый инженер выписка егрн"],
    "Геодезическое обеспечение": ["геодезическое обеспечение строительства разбивочные работы вынос осей", "геодезическая разбивка построение осей контроля монтаж геодезист"],
    "Инженерные изыскания": ["инженерные изыскания подземные коммуникации грунты геология", "геологические исследования инженерно геодезические работы проект"],
}

class DocumentIntelligence:
    def __init__(self):
        texts, labels = [], []
        for category, samples in CATEGORY_TRAINING_DATA.items():
            texts.extend(samples)
            labels.extend([category] * len(samples))
        self.vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), max_features=5000)
        X = self.vectorizer.fit_transform(texts)
        self.classifier = LogisticRegression(max_iter=1000)
        self.classifier.fit(X, labels)

    def classify(self, title: str, text: str) -> str:
        prediction = self.classifier.predict(self.vectorizer.transform([f"{title} {text}"]))
        return str(prediction[0])

    def search(self, documents: list[dict], query: str) -> list[dict]:
        if not documents:
            return []
        corpus = [f"{d['title']} {d.get('text', '')}" for d in documents]
        vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), max_features=10000)
        matrix = vectorizer.fit_transform(corpus + [query])
        similarities = cosine_similarity(matrix[-1], matrix[:-1]).flatten()
        ranked = sorted(zip(documents, similarities), key=lambda item: item[1], reverse=True)
        results = []
        for document, score in ranked:
            if score >= 0.05:
                item = dict(document)
                item["score"] = round(float(score), 4)
                results.append(item)
        return results

intelligence = DocumentIntelligence()
