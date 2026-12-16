"""Word lists behind the deterministic concept fallback.

These are general language resources, not test data: ordinary English
words that are never a topic, and named technologies or engineering
topics that are. The fallback keeps a token when it is identifier-shaped
(mixed case, a digit, `_`/`-`, or a short vowelless acronym such as
`jwt`) or when it is a known technology term. Everything else is prose.

Why a list at all: word shape alone cannot tell `redis` (a topic) from
`login` (an action in a sentence). A curated vocabulary is explicit and
testable, and it does not guess.

The words are one space-separated block so the file stays readable and
short; `split()` builds the set at import time.
"""

from __future__ import annotations

# Function words, pronouns, greetings, time words and the ordinary verbs
# and nouns that show up in every message. A token here is never a topic.
COMMON_WORDS = frozenset(
    """
    a about after again against all also am an and any anyone are around as
    ask asked at back bad be because been before being best better between
    big both but by came can change changed check checking come could day
    days decide decided deploy deployed did do does done down during each
    early easy either else enough even ever every everybody everyone
    everything few find fine first fix fixed folks for found from get gets
    getting give given go going good got great guys had has have having he
    hello help her here hey hi him his how i if in into is it its just keep
    kept know known last later least less let like little log login look
    looking made make makes making many may me merge merged might more most
    move moved moving much must my need needed needs never new next nice no
    nobody not nothing now of off ok okay old on once one only or other
    others our out over own page part people plan planned please problem put
    question quite ran really release released remove removed review right
    roll rolling run running said same say see seen she ship shipped should
    sign since small so some someone soon start started still stop stopped
    such switch switched take taken team tell test tested testing than thank
    thanks that the their them then there these they thing think this those
    though through time to today together told tomorrow tonight too took try
    tried two under until up update updated us use used using very want
    wanted was way we week well went were what when where which while who why
    will with work worked would year yes yet you your
    """.split()
)

# Named technologies, protocols and engineering topics. Lowercase; the
# fallback compares case-insensitively and keeps the token as written.
TECHNOLOGY_TERMS = frozenset(
    """
    analytics api authentication authorization cache caching container database
    deployment django dns docker embedding embeddings fastapi golang
    graphql grpc http https index indexing ingestion java javascript jwt
    kafka kubernetes latency llm migration mongo mongodb neo4j node nosql
    oauth pipeline postgres postgresql python queue rag react redis
    retrieval rust sql ssl streams tcp throughput tls typescript vector
    webhook worker
    """.split()
)
