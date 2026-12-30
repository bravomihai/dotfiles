"""Keep temporary Git repositories independent of the developer's configuration."""
import os
from unittest.mock import patch


def isolated_git(home):
    # Include subprocesses run by the code under test, including git verify-commit.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "SSH_"))}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"),
               XDG_STATE_HOME=str(home / ".local/state"),
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_AUTHOR_NAME="Lab", GIT_AUTHOR_EMAIL="lab@example.invalid",
               GIT_COMMITTER_NAME="Lab", GIT_COMMITTER_EMAIL="lab@example.invalid",
               GIT_TERMINAL_PROMPT="0")
    return patch.dict(os.environ, env, clear=True)
