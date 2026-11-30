#!/usr/bin/env bash
# push.sh - land a commit on main when a workflow may be pushing too.
#
# The hourly jobs commit a 29MB el_bots.db and a generated data.js, and
# neither can be merged line by line, so a race has to be resolved by
# taking theirs and rebuilding rather than by merging.
#
# The obvious way to do that - reset --hard origin/main, rebuild,
# commit - is wrong, and quietly so: reset throws away the commit that
# is being pushed, so the retry rebuilds from source that no longer
# holds the change and lands a commit that does nothing. That happened
# once; the work came back out of the reflog.
#
# So: rebase to keep the commit, and resolve only the two generated
# files by taking the remote's copy. Source conflicts are left alone -
# they are a real disagreement and want a person.
set -u
GENERATED=(public/data.js el_bots.db)

for attempt in 1 2 3; do
  git push --quiet origin main && { echo "pushed"; exit 0; }
  echo "push $attempt raced; rebasing onto origin/main"
  git fetch --quiet origin || exit 1
  if ! git rebase --quiet origin/main 2>/dev/null; then
    for f in "${GENERATED[@]}"; do
      git checkout --theirs -- "$f" 2>/dev/null && git add "$f"
    done
    if [ -n "$(git diff --name-only --diff-filter=U)" ]; then
      echo "conflict outside the generated files:"
      git diff --name-only --diff-filter=U
      git rebase --abort
      exit 1
    fi
    GIT_EDITOR=true git rebase --continue >/dev/null || { git rebase --abort; exit 1; }
  fi
  python3 el_site.py --out public/index.html >/dev/null || exit 1
  git add -A
  git diff --cached --quiet || git commit --quiet --amend --no-edit
done

echo "still racing after 3 attempts"
exit 1
