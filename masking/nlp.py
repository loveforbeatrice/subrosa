"""spaCy modeline ihtiyaç duymayan asgari NLP motoru.

Presidio'nun AnalyzerEngine'i her analizden önce metni bir NLP motoruna verir ve
yalnızca iki şey için kullanır: NER varlıkları (PERSON/ORGANIZATION/LOCATION) ve
bağlam kelimesiyle puan artırma (bir IP'nin yanında "ip" yazıyorsa skoru yükselir).

Regex tabanlı tespitlerde NER'e hiç ihtiyaç yok; puan artırma ise yalnızca token
metinlerine ve konumlarına bakar, cümle yapısına veya sözcük türüne bakmaz. Bu
yüzden kelimeleri bir regex ile çıkarmak spaCy ile aynı sonucu veriyor — ama 500MB
model yüklemeden ve 10 kat hızlı. tests/test_nlp.py bu eşdeğerliği spaCy'ye karşı
doğrular.

Tek fark: spaCy sözcükleri köküne indirger ("addresses" -> "address"), bu motor
yalnızca küçük harfe çevirir. Dolayısıyla bağlam kelimesinin çekimli hâlleri puan
artışı kazandırmaz. Etkisi sadece skor değeridir, tespitin kendisi değişmez.
"""

from __future__ import annotations

import re

from presidio_analyzer.nlp_engine import NlpArtifacts, NlpEngine

_WORD = re.compile(r"\w+", re.UNICODE)

ENGINE_NAME = "regex"


class RegexNlpEngine(NlpEngine):
    """Metni kelimelere ayıran, model yüklemeyen NlpEngine."""

    def load(self) -> None:
        pass

    def is_loaded(self) -> bool:
        return True

    def process_text(self, text: str, language: str) -> NlpArtifacts:
        tokens: list[str] = []
        indices: list[int] = []
        for match in _WORD.finditer(text):
            tokens.append(match.group(0))
            indices.append(match.start())

        return NlpArtifacts(
            entities=[],
            tokens=tokens,
            tokens_indices=indices,
            lemmas=[token.lower() for token in tokens],
            nlp_engine=self,
            language=language,
        )

    def process_batch(self, texts, language, **kwargs):
        for text in texts:
            yield text, self.process_text(text, language)

    # Durak kelime/noktalama ayıklaması sözlük gerektirir; bağlam kelimeleri zaten
    # kural sahibinin açıkça yazdığı kelimeler olduğundan filtrelemeye gerek yok.
    def is_stopword(self, word: str, language: str) -> bool:
        return False

    def is_punct(self, word: str, language: str) -> bool:
        return False

    def get_supported_entities(self) -> list[str]:
        return []

    def get_supported_languages(self) -> list[str]:
        return ["en"]
