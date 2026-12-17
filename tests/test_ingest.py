import pytest

from courses import ingest, qa

VTT = """WEBVTT

1
00:00:01.000 --> 00:00:04.000
Hello and <b>welcome</b> to the course.

2
00:00:04.500 --> 00:00:07.000
Hello and <b>welcome</b> to the course.

3
01:02:03.250 --> 01:02:05.000
Pandas &amp; NumPy are covered later.

NOTE this is a comment

4
00:12.000 --> 00:14.000
Short timestamps work too.
"""


def test_parse_vtt_times_tags_and_repeats():
    assert ingest.parse_vtt(VTT) == [
        (1, "Hello and welcome to the course."),
        (3723, "Pandas & NumPy are covered later."),
        (12, "Short timestamps work too."),
    ]


def test_chunks_have_target_size_overlap_and_start_time():
    segs = [(i * 5, " ".join(f"w{i}_{j}" for j in range(20))) for i in range(30)]  # 600 words
    chunks = ingest.chunk_segments(segs)
    assert len(chunks) >= 3
    assert chunks[0][0] == 0
    for start, text in chunks[:-1]:
        assert ingest.TARGET_WORDS <= len(text.split()) < ingest.TARGET_WORDS + 20
    # consecutive chunks share some words (overlap) and later chunks start later
    assert set(chunks[0][1].split()) & set(chunks[1][1].split())
    assert chunks[1][0] > chunks[0][0]
    all_words = set(w for _, t in segs for w in t.split())
    assert all_words == set(w for _, t in chunks for w in t.split())


def test_short_lecture_is_one_chunk():
    assert ingest.chunk_segments([(0, "just a few words")]) == [(0, "just a few words")]
    assert ingest.chunk_segments([]) == []


def test_article_html_to_chunks():
    lec = {"text": "<h2>Intro</h2><p>Line one &amp; more.</p><ul><li>Point A</li></ul>"}
    [(start, text)] = ingest.lecture_chunks(lec)
    assert start is None
    assert text == "Intro Line one & more. Point A"


def test_validate_rejects_other_files():
    with pytest.raises(ValueError):
        ingest.validate({"courses": []})
    with pytest.raises(ValueError):
        ingest.validate({"format": "udemy-export-v1", "courses": [{"title": "no id"}]})
    assert ingest.validate({"format": "udemy-export-v1", "courses": [{"id": 1, "title": "A"}]})


def test_links_and_times():
    assert qa.fmt_time(None) == ""
    assert qa.fmt_time(75) == "1:15"
    assert qa.fmt_time(3723) == "1:02:03"
    assert qa.lecture_link("/course/python-bootcamp/", 42, 75) == \
        "https://www.udemy.com/course/python-bootcamp/learn/lecture/42?start=75#overview"
    assert qa.lecture_link("/course/x/", 42, None) == "https://www.udemy.com/course/x/learn/lecture/42#overview"
    assert qa.lecture_link(None, 42, 5) is None


def test_base64_and_list_embeddings_decode_the_same():
    import base64

    import numpy as np

    from courses import llm
    v = np.array([0.5, -1.25, 3.0], dtype=np.float32)
    assert np.array_equal(llm._vector(base64.b64encode(v.tobytes()).decode()), v)
    assert np.array_equal(llm._vector([0.5, -1.25, 3.0]), v)
