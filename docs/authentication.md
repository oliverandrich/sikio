# Authentication

Accounts sign in with passkeys only, through the app `ithibati`.
No account has a password.

## Joining

The first account needs an invitation the operator prints on the host with `manage.py claim`.
That account becomes the administrator; see [Operations](operations.md#claim-the-instance).
Every later account needs an invitation from a member.

**Invitations** under Settings creates a link and lists the open ones.
A link works once and expires after seven days.
Only a digest of its token is stored, so the link is shown once.
Its token follows `#`, which no request carries, so no access log records it.
Each member may create twenty invitations in 24 hours.
A member withdraws the invitations they sent; an administrator withdraws any.

The invitee opens the link, enters a username, and creates a passkey.
The browser or password manager stores the passkey.
Sikio then shows twelve recovery codes once.

### Usernames or addresses

An instance names its accounts by username or addresses them by email; the operator chooses.
With addresses, an invitation names the address and Sikio mails the link there.
The invitee cannot choose another address, so receiving the link proves control of it.
A failed delivery shows the link to the inviter instead.

A member changes their address under Settings, then **Email address**.
Asking needs a passkey confirmation from the last five minutes.
Sikio mails a link to the new address; until it is followed, the old address holds.
Only the same account, signed in, confirms it with a button on the link's page.
Signed out, the page asks for a sign-in and the tab keeps the link meanwhile.
A request expires after seven days, and a new one replaces it.
An address of another account or of an open invitation is refused.
An account may ask five times a day.
After the change, the old address gets a notice.
Passkeys and sessions stay valid, since sign-in uses no identifier.
A password manager keeps showing the old address as the passkey's name.

## Signing in

`/login/` offers the passkeys this browser knows, in the username field's autofill and on its button.
`/recover/` signs in with a recovery code instead.
Each recovery code works once, and a code carries 80 bits.
Signing in with the last one shows a new set at once.

## Confirmation

Some actions need a passkey confirmation from the last five minutes:

- adding or deleting a passkey,
- opening the recovery codes page,
- changing the address,
- connecting a browser extension,
- entering the admin site, where five idle minutes end the confirmation.

A recovery code confirms as well.

## Passkeys and recovery codes

**Passkeys** under Settings adds, renames and removes passkeys.
The last passkey cannot be removed.
**Sign out on all devices** on that page ends every session of the account, this one included.
It also closes every open live update of the account and disconnects its browser extensions.
An extension still wanted connects again.
**Recovery codes** asks for a confirmation first.
It shows how many codes are unused and creates a new set, which replaces the old one.

## Browser extensions

A browser extension connects to an account through an authorization code with PKCE (RFC 7636, S256).
The extension opens `/extension/connect` in a tab or in its sign-in window.
Only Sikio's own `/extension/connected` and Firefox's and Chrome's extension addresses receive a code.
Connecting needs a recent confirmation, since the token gives lasting access.
A sign-in through the connect page's own link counts as that confirmation, for connecting only.
The code works once, for a minute, and only with its verifier.
The extension exchanges it for a token at `POST /api/v1/token`.

**Browser extensions** under Settings lists connected extensions with their last use and disconnects them.
A disconnected token stops working at its next request.
Sikio stores digests of codes and tokens only.
[Extension API](api.md) describes the requests.

## Limits

Sign-in has no rate limit of its own.
Passkeys leave nothing to guess, recovery codes carry 80 bits, and extension tokens 256.
The limits Sikio keeps protect people outside the instance: twenty invitations and five address changes per account a day.
[Operations](operations.md#limits-at-the-edge) shows how to stop floods of requests at the proxy.
