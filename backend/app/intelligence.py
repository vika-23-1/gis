from time import perf_counter
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import cross_val_score, StratifiedKFold
from sklearn.pipeline import Pipeline

class DocumentIntelligence:
    """Учится только на документах, размеченных реальными пользователями."""
    def __init__(self):
        self.pipeline = None
        self.samples = 0
        self.accuracy = None

    def fit(self, examples):
        examples = [(text, label) for text, label in examples if text.strip() and label]
        self.samples = len(examples)
        labels = [label for _, label in examples]
        if len(set(labels)) < 2:
            self.pipeline = None
            self.accuracy = None
            return
        texts = [text for text, _ in examples]
        counts = {label: labels.count(label) for label in set(labels)}
        folds = min(5, min(counts.values()))
        self.accuracy = None
        if folds >= 2:
            cv = StratifiedKFold(n_splits=folds, shuffle=True, random_state=42)
            evaluator = Pipeline([("tfidf", TfidfVectorizer(max_features=30000, ngram_range=(1, 2), sublinear_tf=True)), ("classifier", LogisticRegression(max_iter=1000, class_weight="balanced"))])
            try:
                self.accuracy = float(cross_val_score(evaluator, texts, labels, cv=cv, scoring="accuracy").mean())
            except ValueError:
                self.accuracy = None
        self.pipeline = Pipeline([("tfidf", TfidfVectorizer(max_features=30000, ngram_range=(1, 2), sublinear_tf=True)), ("classifier", LogisticRegression(max_iter=1000, class_weight="balanced"))])
        self.pipeline.fit(texts, labels)

    def predict(self, text):
        if self.pipeline is None or not text.strip():
            return None, 0.0
        started = perf_counter()
        label = self.pipeline.predict([text])[0]
        elapsed = (perf_counter() - started) * 1000
        return label, elapsed


def rank_documents(query, documents, limit=50):
    """TF-IDF + cosine similarity against indexed names and extracted contents."""
    started = perf_counter()
    if not query.strip() or not documents:
        return [], (perf_counter() - started) * 1000
    texts = [f"{doc.title} {doc.original_name} {doc.extracted_text or ''}" for doc in documents]
    vectorizer = TfidfVectorizer(max_features=50000, ngram_range=(1, 2), sublinear_tf=True)
    try:
        matrix = vectorizer.fit_transform(texts + [query])
        scores = (matrix[:-1] @ matrix[-1].T).toarray().ravel()
    except ValueError:
        scores = [0.0] * len(documents)
    ranked = sorted(((documents[i], float(score)) for i, score in enumerate(scores) if score > 0), key=lambda x: x[1], reverse=True)[:limit]
    return ranked, (perf_counter() - started) * 1000
