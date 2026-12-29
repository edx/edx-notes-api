from unittest.mock import Mock, patch

from django.conf import settings
from django.test import TestCase
from rest_framework.test import APIRequestFactory

from notesapi.v1.models import Note
from notesapi.v1.paginators import NotesPaginator
from notesapi.v1.views import meilisearch

from .helpers import get_id_token


class MeilisearchTest(TestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        meilisearch.connect_signals()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        meilisearch.disconnect_signals()

    def setUp(self):
        self.enterContext(
            patch.object(meilisearch.Client, "meilisearch_client", Mock())
        )
        self.enterContext(patch.object(meilisearch.Client, "meilisearch_index", Mock()))

    @property
    def note_dict(self):
        return {
            "user": "test_user_id",
            "usage_id": "i4x://org/course/html/52aa9816425a4ce98a07625b8cb70811",
            "course_id": "org/course/run",
            "text": "test note text",
            "quote": "test note quote",
            "ranges": [
                {
                    "start": "/p[1]",
                    "end": "/p[1]",
                    "startOffset": 0,
                    "endOffset": 10,
                }
            ],
            "tags": ["apple", "pear"],
        }

    def test_save_delete_note(self):
        note = Note.create(self.note_dict)
        note.save()
        note_id = note.id

        meilisearch.Client.meilisearch_index.add_documents.assert_called_with(
            [
                {
                    "id": note_id,
                    "user_id": "test_user_id",
                    "course_id": "org/course/run",
                    "text": "test note text",
                }
            ]
        )

        note.delete()
        meilisearch.Client.meilisearch_index.delete_document.assert_called_with(note_id)

    def test_get_queryset_no_result(self):
        queryset = meilisearch.AnnotationSearchView().get_queryset()
        assert not queryset.all()

    def test_get_queryset_one_match(self):
        note1 = Note.create(self.note_dict)
        note2 = Note.create(self.note_dict)
        note1.save()
        note2.save()
        view = meilisearch.AnnotationSearchView()
        view.params = {
            "text": "dummy text",
            "user": "someuser",
            "course_id": "course/id",
        }
        with patch.object(
            meilisearch.Client.meilisearch_index,
            "search",
            Mock(return_value={"hits": [{"id": note2.id}]}),
        ) as mock_search:
            queryset = view.get_queryset()
            mock_search.assert_called_once_with(
                "dummy text",
                {
                    "limit": settings.MAX_NOTES_PER_COURSE,
                    "filter": ["user_id = 'someuser'", "course_id = 'course/id'"],
                    "attributesToRetrieve": ["id"],
                },
            )
            assert [note2.id] == [note.id for note in queryset]

    def test_search_pages(self):
        """
        The pages of a text search have every match once, also when page_size is above the maximum.
        """
        notes = [Note.create(self.note_dict) for _ in range(5)]
        for note in notes:
            note.save()
        note_ids = [note.id for note in notes]

        def search(_text, params):
            offset = params.get("offset", 0)
            return {"hits": [{"id": note_id} for note_id in note_ids[offset:offset + params["limit"]]]}

        meilisearch.Client.meilisearch_index.search = search
        self.enterContext(patch.object(NotesPaginator, "max_page_size", 2))

        for page_size in (2, 10000):
            found = []
            for page, expected_rows in ((1, 2), (2, 2), (3, 1)):
                request = APIRequestFactory().get(
                    "/api/v1/search/",
                    {
                        "user": "test_user_id",
                        "course_id": "org/course/run",
                        "text": "note",
                        "page": page,
                        "page_size": page_size,
                    },
                    HTTP_X_ANNOTATOR_AUTH_TOKEN=get_id_token("test_user_id"),
                )
                response = meilisearch.AnnotationSearchView.as_view()(request)
                assert response.status_code == 200
                assert response.data["total"] == 5
                assert len(response.data["rows"]) == expected_rows
                found += [int(row["id"]) for row in response.data["rows"]]
            assert sorted(found) == sorted(note_ids)
