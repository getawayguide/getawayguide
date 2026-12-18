#!/bin/sh
# Drafts pre-push guard (2026-11-30). The old hook, which refused every push,
# is kept as pre-push.bak. Canonical copy: Travel Blog/tools/drafts_pre_push.sh;
# hooks are not cloned, so install it in every clone of Drafts with
#   python tools/drafts_remote_sync.py --install-hook
# (drafts_remote_sync.py refuses to push from a clone that lacks it).
#
# Kevin approved ONE private remote for this repo on 2026-11-30. These are
# unpublished articles and journals; the parent repo getawayguide/getawayguide
# is PUBLIC, so a push anywhere else would publish them. This hook allows a
# push only when ALL of these hold:
#   1. the URL is exactly the private drafts repo below, with or without the
#      ".git" (a Claude cloud session's clone has none; 2026-12-15), nothing else
#   2. the repo is NOT publicly readable: an anonymous GitHub API request for
#      it must return 404. A 200 is refused unless its own answer says
#      "private": true (a cloud session's proxy signs the request, so GitHub
#      answers it with the private repo; a public repo says false either way).
#      If GitHub can't be asked (offline, rate limit), a successful check from
#      the last 24h is accepted, otherwise refuse.
#   3. if gh is installed and logged in, `gh api` must also say private=true
#   4. no ref is deleted and nothing is force-pushed (every update must be a
#      fast-forward of what the remote has)

# laptop stress test 2026-12-18 (F21): launchd runs the sync with PATH=/usr/bin:/bin:/usr/sbin:/sbin, where Homebrew's gh
# is not found, so step 3 below was skipped without a word. Homebrew's folders are looked in too.
PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"; export PATH

ALLOWED_URL="https://github.com/getawayguide/getawayguide-drafts.git"
API_URL="https://api.github.com/repos/getawayguide/getawayguide-drafts"
REPO_SLUG="getawayguide/getawayguide-drafts"
GIT_DIR_ABS=$(git rev-parse --absolute-git-dir)
CACHE="$GIT_DIR_ABS/drafts-remote-private.ok"
ZERO=0000000000000000000000000000000000000000

remote_name="$1"
url="$2"

refuse() {
    echo "REFUSED (Drafts pre-push): $1" >&2
    echo "  Drafts may only be pushed to $ALLOWED_URL, and only while it is PRIVATE." >&2
    exit 1
}

# 1. exact URL (the same repo with or without the trailing .git)
[ "$url" = "$ALLOWED_URL" ] || [ "$url.git" = "$ALLOWED_URL" ] || refuse "remote '$remote_name' is '$url', not the private drafts repo."

# 2. not publicly readable
BODY="$GIT_DIR_ABS/drafts-remote-check.json"
code=$(curl -s -o "$BODY" -w '%{http_code}' --max-time 20 \
       -H 'User-Agent: drafts-pre-push-hook' "$API_URL" 2>/dev/null)
said_private=$(tr -d ' \n\r\t' < "$BODY" 2>/dev/null | grep -c '"private":true')
rm -f "$BODY"
case "$code" in
    404)
        date +%s > "$CACHE" ;;
    200)
        if [ "$said_private" = "1" ]; then
            date +%s > "$CACHE"
        else
            rm -f "$CACHE"
            refuse "GitHub serves $REPO_SLUG to anonymous visitors, so it is PUBLIC. Make it private first."
        fi ;;
    *)
        now=$(date +%s)
        last=$(cat "$CACHE" 2>/dev/null || echo 0)
        case "$last" in ''|*[!0-9]*) last=0 ;; esac
        if [ $((now - last)) -gt 86400 ]; then
            refuse "could not confirm the repo is private (GitHub answered '$code') and there is no check from the last 24h."
        fi
        echo "Drafts pre-push: GitHub answered '$code'; using the privacy check from $(( (now - last) / 60 )) min ago." >&2 ;;
esac

# 3. authenticated check, when gh is available and logged in
if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
    priv=$(gh api "repos/$REPO_SLUG" --jq .private 2>/dev/null)
    [ "$priv" = "true" ] || refuse "gh api says repos/$REPO_SLUG private='$priv'."
fi

# 4. no deletes, no force pushes
while read -r local_ref local_sha remote_ref remote_sha; do
    [ -z "$local_ref" ] && continue
    [ "$local_sha" = "$ZERO" ] && refuse "deleting '$remote_ref' on the remote is not allowed from this hook."
    if [ "$remote_sha" != "$ZERO" ]; then
        git cat-file -e "$remote_sha^{commit}" 2>/dev/null \
            || refuse "the remote's '$remote_ref' has commits this clone doesn't have. Pull (rebase) first."
        git merge-base --is-ancestor "$remote_sha" "$local_sha" \
            || refuse "'$remote_ref' would not be a fast-forward (force push). Never force-push Drafts."
    fi
done

exit 0
