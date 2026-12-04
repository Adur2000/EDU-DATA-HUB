"""Google-indexing audit for the public marketing site.

Guards the rules from the SEO review:

* every public marketing page is crawlable (200, no ``noindex``) and carries a
  self-referencing canonical URL on the FINAL production domain — never on a
  temporary development/preview host;
* ``robots.txt`` and ``sitemap.xml`` are served on the production domain and
  list only public pages;
* the credential pages (main login, portal login) are ``noindex``;
* private application routes (dashboards, Control Tower, records, exports)
  redirect anonymous visitors to login — authentication, not robots.txt, is
  what protects them;
* the legacy ``/home/`` duplicate of the homepage 301s to ``/``.
"""
from django.test import TestCase

PROD = "https://edudatahub.app"

PUBLIC_PAGES = (
    "/",
    "/tour/",
    "/pricing/",
    "/privacy/",
    "/terms/",
    "/book-demo/",
    "/book-consultation/",
    "/contact/",
    "/testimonial/",
)


class CanonicalDomainTests(TestCase):
    def test_public_pages_crawlable_with_production_canonical(self):
        for path in PUBLIC_PAGES:
            res = self.client.get(path)
            self.assertEqual(res.status_code, 200, path)
            self.assertContains(
                res,
                f'<link rel="canonical" href="{PROD}{path}">',
                msg_prefix=f"canonical for {path}",
            )
            self.assertContains(
                res,
                f'<meta property="og:url" content="{PROD}{path}">',
                msg_prefix=f"og:url for {path}",
            )
            # A stray noindex on a marketing page would de-index it.
            self.assertNotContains(res, "noindex", msg_prefix=f"noindex on {path}")

    def test_public_pages_share_a_preview_card(self):
        """Shared links must show a picture: og:image + twitter:image, absolute
        on the production domain, and the card itself must be served."""
        card = f"{PROD}/static/images/edudatahub-social-card.png"
        for path in PUBLIC_PAGES:
            res = self.client.get(path)
            self.assertContains(
                res, f'<meta property="og:image" content="{card}">',
                msg_prefix=f"og:image for {path}",
            )
            self.assertContains(
                res, f'<meta name="twitter:image" content="{card}">',
                msg_prefix=f"twitter:image for {path}",
            )
            self.assertContains(res, 'name="twitter:card" content="summary_large_image"')
        # The card must ship with the site (collectstatic picks it up), not
        # 404 on the deploy.
        from django.contrib.staticfiles import finders

        self.assertIsNotNone(finders.find("images/edudatahub-social-card.png"))

    def test_public_pages_have_titles_and_descriptions(self):
        for path in PUBLIC_PAGES:
            res = self.client.get(path)
            body = res.content.decode()
            self.assertIn("<title>", body, path)
            self.assertIn('name="description"', body, path)

    def test_home_alias_permanently_redirects_to_root(self):
        """/home/ used to duplicate the homepage — it must 301 to "/"."""
        res = self.client.get("/home/")
        self.assertEqual(res.status_code, 301)
        self.assertEqual(res["Location"], "/")

    def test_public_home_is_server_rendered_and_linked(self):
        """Primary content and links must be crawlable without JavaScript."""
        body = self.client.get("/").content.decode()
        self.assertIn("<h1", body)
        self.assertIn('href="/tour/"', body)
        self.assertIn('href="/pricing/"', body)
        self.assertIn("Book a Demo", body)


class RobotsAndSitemapTests(TestCase):
    def test_robots_allows_marketing_disallows_private_app(self):
        res = self.client.get("/robots.txt")
        self.assertEqual(res.status_code, 200)
        body = res.content.decode()
        # Sitemap pointer on the production domain, not the request host.
        self.assertIn(f"Sitemap: {PROD}/sitemap.xml", body)
        self.assertIn("Allow: /", body)
        for private in ("/login/", "/dashboard/", "/control-tower/",
                        "/teacher/", "/parent/", "/student/", "/admin/"):
            self.assertIn(f"Disallow: {private}", body)

    def test_sitemap_lists_public_pages_on_production_domain(self):
        res = self.client.get("/sitemap.xml")
        self.assertEqual(res.status_code, 200)
        self.assertIn(res["Content-Type"], ("application/xml", "text/xml"))
        body = res.content.decode()
        self.assertIn(f"<loc>{PROD}/</loc>", body)
        for path in PUBLIC_PAGES:
            self.assertIn(f"<loc>{PROD}{path}</loc>", body, path)
        # Exactly the approved public pages (plus one per module page) —
        # nothing more, so private routes and thanks content never enter it.
        from website.module_pages import all_modules

        self.assertEqual(body.count("<loc>"), len(PUBLIC_PAGES) + len(all_modules()))
        for excluded in ("/testimonial/thanks/", "/book-demo/thanks/",
                         "/book-consultation/thanks/", "/change-password/"):
            self.assertNotIn(excluded, body)
        # Never the test/preview host …
        self.assertNotIn("testserver", body)
        self.assertNotIn("localhost", body)
        # … and never a private application route.
        for private in ("/login/", "/dashboard/", "/control-tower/",
                        "/students/", "/teacher/", "/admin/",
                        "/reports/export/", "/finance/"):
            self.assertNotIn(f"{PROD}{private}", body)


class LoginNoindexTests(TestCase):
    def test_main_login_is_noindex(self):
        res = self.client.get("/login/")
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'name="robots" content="noindex')

    def test_portal_login_is_noindex(self):
        res = self.client.get("/portal-login/")
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'name="robots" content="noindex')


class PrivateRouteProtectionTests(TestCase):
    """robots.txt is a hint, not protection — anonymous visitors must be
    redirected by authentication on every private route checked here."""

    PRIVATE = (
        "/dashboard/",
        "/teacher/dashboard/",
        "/parent/dashboard/",
        "/student/dashboard/",
        "/control-tower/website/",
        "/control-tower/demos/",
        "/reports/export/academic/excel/",
        "/finance/",
        "/students/1/",
        "/reports/finance/",
    )

    def test_anonymous_visitors_are_redirected_to_login(self):
        for path in self.PRIVATE:
            res = self.client.get(path)
            self.assertEqual(res.status_code, 302, path)
            self.assertIn("/login/", res["Location"], path)

    def test_no_private_data_in_public_responses(self):
        """A smoke check that public HTML never contains record-level data."""
        for path in PUBLIC_PAGES:
            body = self.client.get(path).content.decode()
            for leak in ("student_id", "parent_phone", "kra_pin",
                         "access_temp_password", "is_superuser"):
                self.assertNotIn(leak, body, f"{leak} leaked on {path}")
