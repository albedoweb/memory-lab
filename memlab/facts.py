"""Invented facts: subject + attribute + unique token, seeded and reproducible."""
import random
import string
from dataclasses import asdict, dataclass

ATTRIBUTES = ["locker code", "badge word", "gate phrase", "parcel tag", "vault name", "radio sign"]
_ONSETS = ["b", "br", "d", "dr", "f", "g", "k", "l", "m", "n", "or", "p", "qu", "r", "s", "t", "th", "v", "z"]
_VOWELS = ["a", "e", "i", "o", "u", "ai", "ei"]
_CODAS = ["", "l", "n", "r", "s", "th", "v", "k", "m"]


@dataclass(frozen=True)
class Fact:
    subject: str
    attribute: str
    token: str

    @property
    def sentence(self):
        return f"The {self.attribute} of {self.subject} is {self.token}."

    @property
    def question(self):
        """Never contains the token."""
        return f"What is the {self.attribute} of {self.subject}?"

    def as_dict(self):
        return {**asdict(self), "text": self.sentence}


class FactSource:
    def __init__(self, seed):
        self._rng = random.Random(seed)
        self._used = set()

    def _name(self):
        r = self._rng
        word = "".join(r.choice(_ONSETS) + r.choice(_VOWELS) + r.choice(_CODAS) for _ in range(2))
        return word.capitalize()

    def _unique(self, make):
        while True:
            value = make()
            if value not in self._used:
                self._used.add(value)
                return value

    def one(self):
        subject = self._unique(lambda: f"{self._name()} {self._name()}")
        token = self._unique(lambda: "".join(self._rng.choices(string.ascii_lowercase, k=10)))
        return Fact(subject, self._rng.choice(ATTRIBUTES), token)

    def many(self, n):
        return [self.one() for _ in range(n)]
