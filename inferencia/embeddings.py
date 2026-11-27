"""
Embedding do texto pra guardar no Qdrant.

No C2 o TF-IDF mudava o vocabulario a cada documento novo, e ai o tamanho do
vetor mudava junto. Num banco vetorial a dimensao tem que ser fixa, entao aqui
uso HashingVectorizer: sempre devolve 256 posicoes e nao precisa treinar.
"""
import os

from sklearn.feature_extraction.text import HashingVectorizer

DIMENSAO = int(os.getenv("VETOR_DIM", "256"))

_hash = HashingVectorizer(n_features=DIMENSAO, ngram_range=(1, 2), alternate_sign=False,
                          norm="l2", strip_accents="unicode")


def vetorizar(texto):
    return [round(float(x), 6) for x in _hash.transform([texto]).toarray()[0]]
