# Localization

Sikio speaks English and German.

The page follows the browser's `Accept-Language` header.
A browser that asks for neither language gets `LANGUAGE_CODE`, English by default.
A member may choose a language under Settings.
That choice overrides the browser while the member is signed in.
Choosing the browser's language again returns to the header.

Mails go out in the language of the request that sends them, such as the inviter's.

## Translations

`sikio/locale` holds the German catalogue; the package django-ithibati brings its own.
Sikio's versions of ithibati's pages put their texts into Sikio's catalogue as well.
After adding or changing a text, update the catalogue:

```sh
mise run messages
```

Then translate the new entries.
`tests/test_translations.py` fails on a missing, empty or fuzzy translation.
The German texts use Sikio's terms: Eintrag, Bibliothek, Verlauf, Abo, Favoriten, Queue and Inbox.
