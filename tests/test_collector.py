import unittest
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup

from scripts.backfill_openalex_recent import is_retryable
from scripts.collect_daily import (
    FIELDS, clean, clean_affiliation, entry_doi, extract_last_corresponding_author,
    normalize_doi, reconstruct_abstract, fetch_openalex_work,
)


class CollectorTests(unittest.TestCase):
    def test_fixed_csv_schema(self):
        self.assertEqual(len(FIELDS), 16)
        self.assertEqual(FIELDS[0], "正文")
        self.assertEqual(FIELDS[-1], "Comment")

    def test_doi_normalization(self):
        self.assertEqual(normalize_doi("https://doi.org/10.1038/s41586-026-00001-1"),
                         "10.1038/s41586-026-00001-1")
        self.assertEqual(entry_doi({"link": "https://doi.org/10.1038/s41586-026-00001-1"}),
                         "10.1038/s41586-026-00001-1")
        self.assertEqual(entry_doi({"dc_identifier": "doi:10.1038/s41586-026-00001-1"}),
                         "10.1038/s41586-026-00001-1")
        self.assertEqual(entry_doi({"dc:identifier": ["urn:doi:10.1126/science.aeh6251"]}),
                         "10.1126/science.aeh6251")

    def test_clean_collapses_whitespace(self):
        self.assertEqual(clean("A  title\nwith   spaces"), "A title with spaces")
        self.assertEqual(clean(BeautifulSoup("<p>A <b>bold</b> title</p>", "html.parser")),
                         "A bold title")

    def test_affiliation_cleanup_removes_email_and_url_noise(self):
        value = clean_affiliation(
            "Department of Chemistry, Example University. author@example.edu | https://example.edu/profile"
        )
        self.assertEqual(value, "Department of Chemistry, Example University")

    def test_selects_last_explicit_corresponding_author_in_byline_order(self):
        work = {
            "authorships": [
                {"raw_author_name": "Alice First", "author_position": "first",
                 "is_corresponding": True, "raw_affiliation_strings": ["First University"]},
                {"raw_author_name": "Bob Middle", "author_position": "middle",
                 "is_corresponding": False, "raw_affiliation_strings": ["Middle Institute"]},
                {"raw_author_name": "Carol Corresponding", "author_position": "middle",
                 "is_corresponding": True, "raw_affiliation_strings": ["Carol University"]},
                {"raw_author_name": "David Last", "author_position": "last",
                 "is_corresponding": False, "raw_affiliation_strings": ["Last Lab"]},
            ]
        }
        result = extract_last_corresponding_author(work)
        self.assertEqual(result["author"], "Carol Corresponding")
        self.assertEqual(result["affiliations"], ["Carol University"])
        self.assertEqual(result["author_position"], "middle")

    def test_uses_corresponding_author_ids_as_explicit_marker(self):
        work = {
            "corresponding_author_ids": ["https://openalex.org/A2"],
            "authorships": [
                {"raw_author_name": "A", "author": {"id": "https://openalex.org/A1"},
                 "is_corresponding": False, "raw_affiliation_strings": ["A University"]},
                {"raw_author_name": "B", "author": {"id": "https://openalex.org/A2"},
                 "is_corresponding": False, "raw_affiliation_strings": ["B University"]},
            ]
        }
        result = extract_last_corresponding_author(work)
        self.assertEqual(result["author"], "B")
        self.assertEqual(result["affiliations"], ["B University"])

    def test_does_not_treat_author_correction_as_correspondence(self):
        work = {
            "type": "erratum",
            "title": "Author Correction: Example paper",
            "authorships": [{
                "raw_author_name": "Last Author",
                "author_position": "last",
                "is_corresponding": True,
                "raw_affiliation_strings": ["Example University"],
            }],
        }
        result = extract_last_corresponding_author(work)
        self.assertEqual(result["author"], "")
        self.assertEqual(result["affiliations"], [])
        self.assertEqual(result["status"], "openalex_non_correspondence_item")

    def test_does_not_infer_from_last_author_or_work_level_institutions(self):
        work = {
            "corresponding_institution_ids": ["https://openalex.org/I1"],
            "authorships": [
                {"raw_author_name": "First", "author_position": "first", "is_corresponding": False},
                {"raw_author_name": "Last", "author_position": "last", "is_corresponding": False},
            ]
        }
        result = extract_last_corresponding_author(work)
        self.assertEqual(result["author"], "")
        self.assertEqual(result["affiliations"], [])
        self.assertEqual(result["status"], "openalex_no_explicit_corresponding_author")

    def test_uses_raw_affiliation_strings_before_institution_names(self):
        work = {"authorships": [{
            "raw_author_name": "Corresponding",
            "is_corresponding": True,
            "raw_affiliation_strings": ["Department of Energy, Example University"],
            "institutions": [{"display_name": "Example University"}],
        }]}
        result = extract_last_corresponding_author(work)
        self.assertEqual(result["affiliations"], ["Department of Energy, Example University"])
        self.assertEqual(result["affiliation_source"], "raw_affiliation_strings")


    def test_openalex_backfill_only_retries_missing_or_incomplete_metadata(self):
        self.assertTrue(is_retryable({"Comment": "通讯作者数据来源：OpenAlex/openalex_work_not_found"}))
        self.assertTrue(is_retryable({"Comment": "OpenAlex 已识别通讯作者，但未提供可关联的单位"}))
        self.assertFalse(is_retryable({"Comment": "通讯作者数据来源：OpenAlex/openalex_no_explicit_corresponding_author"}))

    def test_reconstructs_openalex_abstract_inverted_index(self):
        index = {"Hello": [0], "world": [1], "again": [2]}
        self.assertEqual(reconstruct_abstract(index), "Hello world again")
        self.assertEqual(reconstruct_abstract(None), "")

    @patch("scripts.collect_daily.SESSION.get")
    def test_fetch_openalex_work_uses_doi_filter(self, mock_get):
        response = Mock()
        response.status_code = 200
        response.json.return_value = {"results": [{"doi": "https://doi.org/10.1038/example",
                                                   "authorships": []}]}
        mock_get.return_value = response
        work = fetch_openalex_work("10.1038/example")
        self.assertEqual(work["doi"], "https://doi.org/10.1038/example")
        self.assertIn("doi:10.1038/example", mock_get.call_args.kwargs["params"]["filter"])


if __name__ == "__main__":
    unittest.main()
