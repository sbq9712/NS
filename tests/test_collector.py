import unittest
from bs4 import BeautifulSoup

from scripts.collect_daily import FIELDS, entry_doi, parse_jats, clean


class CollectorTests(unittest.TestCase):
    def test_fixed_csv_schema(self):
        self.assertEqual(len(FIELDS), 16)
        self.assertEqual(FIELDS[0], "正文")
        self.assertEqual(FIELDS[-1], "Comment")

    def test_doi_normalization_from_feed_link(self):
        class Entry(dict):
            pass
        entry = Entry(link="https://doi.org/10.1038/s41586-026-00001-1")
        self.assertEqual(entry_doi(entry), "10.1038/s41586-026-00001-1")

    def test_explicit_jats_corresponding_author_and_affiliation(self):
        html = """
        <article>
          <contrib-group>
            <contrib contrib-type="author">
              <name><given-names>Alice</given-names><surname>First</surname></name>
              <xref ref-type="aff" rid="aff1">1</xref>
            </contrib>
            <contrib contrib-type="author" corresp="yes">
              <name><given-names>Bob</given-names><surname>Last</surname></name>
              <xref ref-type="aff" rid="aff2">2</xref>
            </contrib>
          </contrib-group>
          <aff id="aff1">First University</aff>
          <aff id="aff2">Second University</aff>
        </article>
        """
        result, method = parse_jats(BeautifulSoup(html, "xml"))
        self.assertEqual(result[0], "Bob Last")
        self.assertEqual(result[1], ["Second University"])
        self.assertEqual(method, "jats_explicit_corresp")

    def test_does_not_assume_last_author_is_corresponding(self):
        html = """
        <article>
          <contrib-group>
            <contrib contrib-type="author"><name><surname>First</surname></name></contrib>
            <contrib contrib-type="author"><name><surname>Last</surname></name></contrib>
          </contrib-group>
        </article>
        """
        result, method = parse_jats(BeautifulSoup(html, "xml"))
        self.assertIsNone(result)
        self.assertEqual(method, "")

    def test_clean_accepts_tag(self):
        soup = BeautifulSoup("<aff>Example <italic>Institute</italic></aff>", "xml")
        self.assertEqual(clean(soup.aff), "Example Institute")


if __name__ == "__main__":
    unittest.main()
