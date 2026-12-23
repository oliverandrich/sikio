# SPDX-License-Identifier: AGPL-3.0-or-later
"""Static file storage: servestatic's compressed manifest storage with one bundled script."""

import subprocess

from django.core.files.base import ContentFile
from django.core.files.storage import InMemoryStorage
from servestatic.storage import CompressedManifestStaticFilesStorage

# The entry that base.html loads; esbuild puts every module it imports into it.
ENTRY = "js/app.js"


class HashedStaticFilesStorage(CompressedManifestStaticFilesStorage):
    """Bundles the entry script and rewrites import statements in *.mjs modules to hashed names.

    The admin still loads ithibati's modules one by one, and they import each other by hashed
    name. servestatic compresses the rewritten files, and SERVESTATIC_KEEP_ONLY_HASHED_FILES
    removes the unhashed copies.
    """

    support_js_module_import_aggregation = True

    def __init__(self, *args, **kwargs):
        # Django rewrites imports in *.js files only, and the modules are *.mjs.
        # The stubs omit Django's private attribute.
        _extension, module_imports = self._js_module_import_aggregation_patterns  # ty: ignore[missing-attribute]
        self.patterns = (*self.patterns, ("*.mjs", module_imports))
        super().__init__(*args, **kwargs)

    def post_process(self, paths, **options):
        if ENTRY in paths and not options.get("dry_run"):
            # Django hashes the file it finds here instead of the collected entry, which stays as
            # it is: a bundle in its place would count as up to date after a failed run.
            paths = {**paths, ENTRY: (self._bundle(), ENTRY)}
        yield from super().post_process(paths, **options)

    def _bundle(self):
        """Returns a storage with the bundle; the entry's modules are all collected by now."""
        # The production image collects its files while it is built and leaves esbuild out.
        from esbuild_bin import find_esbuild_bin

        command = [
            find_esbuild_bin(),
            self.path(ENTRY),
            "--bundle",
            "--format=esm",
            "--minify",
            "--log-level=warning",
            # collectstatic --link leaves links; the imports resolve beside them, not beside
            # the sources.
            "--preserve-symlinks",
            # Minifying drops the comments, and with them the modules' license lines.
            "--banner:js=// SPDX-License-Identifier: AGPL-3.0-or-later",
        ]
        script = subprocess.run(command, check=True, stdout=subprocess.PIPE).stdout
        storage = InMemoryStorage()
        storage.save(ENTRY, ContentFile(script))
        return storage
