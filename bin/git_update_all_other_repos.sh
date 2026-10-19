#!/usr/bin/bash

export SUCCESSES="/home/matias/.cache/git-successfull-updates.txt"
export ERRORS="/home/matias/.cache/git-failed-updates.txt"

touch $ERRORS $SUCCESSES

cat > $SUCCESSES << EOF
---------------------------------
       successfully updated:
---------------------------------

EOF
cat > $ERRORS << EOF
---------------------------------
       failed to update:
---------------------------------

EOF

fd -td -H '\.git$' $GIT_REPOS --exact-depth=3 | while read line; do
    repo="$(dirname "$line")"
    if git -C "$repo" remote -v | rg fetch | rg -q 'https'; then
        echo "$repo" |
        sed -E "s#$GIT_REPOS/(.+)/(.+)#\n        [\2] \#\1/\2#" |
        bat -ppltoml --theme=Monokai\ Extended --highlight-line 2
        if ( git -C "$repo" pull ); then
            printf "%s\n" "$repo" >> $SUCCESSES
        else
            printf "%s\n" "$repo" >> $ERRORS
            echo -e "\e[41mFailed to pull:\e[0m\e[31m ${repo}\e[0m"
        fi
    fi
done

bat $SUCCESSES $ERRORS

