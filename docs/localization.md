# Localization

Sikio speaks English and German.

The page follows the browser's `Accept-Language` header.
A browser that asks for neither language gets `LANGUAGE_CODE`, English by default.
A member may choose a language under Settings.
That choice overrides the browser while the member is signed in.
Choosing the browser's language again returns to the header.

Mails go out in the language of the request that sends them, such as the inviter's.

## Translations

`sikio/locale` and `ithibati/locale` hold one German catalogue each.
ithibati keeps its own, so it can leave the repository with its texts.
After adding or changing a text, update the catalogues:

```sh
mise run messages
```

Then translate the new entries.
`tests/test_translations.py` fails on a missing, empty or fuzzy translation.
The German texts use Sikio's terms: Eintrag, Bibliothek, Verlauf, Abo, Favoriten, Queue and Inbox.
