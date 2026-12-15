#
# ~/.bashrc
#

# If not running interactively, don't do anything
[[ $- != *i* ]] && return

alias ls='ls --color=auto'
alias grep='grep --color=auto'
export SUDO_EDITOR=/usr/bin/nvim
PS1='\[\e[38;2;221;198;255m\]\u@\h \w \$\[\e[0m\] '


case ":$PATH:" in
    *":$HOME/.local/bin:"*) ;;
    *) export PATH="$HOME/.local/bin:$PATH" ;;
esac
if [[ -f ~/.config/bash/local.sh ]]; then
    source ~/.config/bash/local.sh
fi
