-- Editor settings

-- Set the leader before defining keymaps.
vim.g.mapleader = " "

-- Indentation
vim.opt.tabstop = 4
vim.opt.shiftwidth = 4
vim.opt.softtabstop = 4
vim.opt.expandtab = true

-- Search
vim.opt.ignorecase = true
vim.opt.smartcase = false

-- Line numbers
vim.opt.number = true
vim.opt.relativenumber = true

-- Clipboard
vim.opt.clipboard:append("unnamedplus")

-- Plugins

vim.pack.add({
    { src = "https://github.com/nvim-mini/mini.pick", version = "stable" },
    { src = "https://github.com/nvim-mini/mini.pairs", version = "stable" },
    { src = "https://github.com/nvim-treesitter/nvim-treesitter", version = "main" },
    { src = "https://github.com/lewis6991/gitsigns.nvim" },
})

require("mini.pick").setup()
require("mini.pairs").setup()
require("gitsigns").setup()

-- Tree-sitter highlighting
vim.api.nvim_create_autocmd("FileType", {
    group = vim.api.nvim_create_augroup("UserTreesitter", { clear = true }),
    pattern = { "typescript", "typescriptreact", "c", "cpp", "arduino", "python" },
    callback = function(event)
        local lang = vim.treesitter.language.get_lang(event.match)
        if lang and vim.treesitter.language.add(lang) then
            vim.treesitter.start(event.buf, lang)
        end
    end,
})

-- Global keymaps && commands

-- Custom commands
vim.api.nvim_create_user_command("Q", "qall", { desc = "Quit Neovim" })

-- Search and buffers
vim.keymap.set("n", "<leader>ff", "<cmd>Pick files<cr>", { desc = "Find files" })
vim.keymap.set("n", "<leader>fg", "<cmd>Pick grep_live<cr>", { desc = "Search file contents" })
vim.keymap.set("n", "<leader>fb", "<cmd>Pick buffers<cr>", { desc = "Find open buffers" })
vim.keymap.set("n", "<leader><leader>", "<cmd>b#<cr>", { desc = "Switch to alternate buffer" })

-- Window splits
local function split_for_buffer(editor_cmd, terminal_cmd)
    return function()
        if vim.bo.buftype == "terminal" then
            vim.cmd(terminal_cmd)
            vim.cmd.terminal()
            vim.cmd.startinsert()
        else
            vim.cmd(editor_cmd)
        end
    end
end

vim.keymap.set("n", "<leader>sw", split_for_buffer("leftabove split", "leftabove new"), { desc = "Split above" })
vim.keymap.set("n", "<leader>sa", split_for_buffer("leftabove vsplit", "leftabove vnew"), { desc = "Split left" })
vim.keymap.set("n", "<leader>ss", split_for_buffer("rightbelow split", "rightbelow new"), { desc = "Split below" })
vim.keymap.set("n", "<leader>sd", split_for_buffer("rightbelow vsplit", "rightbelow vnew"), { desc = "Split right" })

-- Window navigation
vim.keymap.set("n", "<leader>ww", "<cmd>wincmd k<cr>", { desc = "Focus window above" })
vim.keymap.set("n", "<leader>wa", "<cmd>wincmd h<cr>", { desc = "Focus window left" })
vim.keymap.set("n", "<leader>ws", "<cmd>wincmd j<cr>", { desc = "Focus window below" })
vim.keymap.set("n", "<leader>wd", "<cmd>wincmd l<cr>", { desc = "Focus window right" })
vim.keymap.set("t", "<Esc>", [[<C-\><C-n>]], { desc = "Exit terminal mode" })

vim.api.nvim_create_autocmd("TermOpen", {
    group = vim.api.nvim_create_augroup("ToggleTerminalSessions", { clear = true }),
    callback = function(event)
        local tab = vim.api.nvim_get_current_tabpage()
        local saved = vim.t[tab].toggle_terminal_buffers or {}

        if not vim.tbl_contains(saved, event.buf) then
            table.insert(saved, event.buf)
        end
        vim.t[tab].toggle_terminal_buffers = saved
    end,
})

vim.keymap.set({ "n", "i", "t" }, "<C-`>", function()
    local tab = vim.api.nvim_get_current_tabpage()
    local saved = vim.t[tab].toggle_terminal_buffers or {}

    -- With only one tab, also recover terminals opened before this mapping was loaded.
    if #vim.api.nvim_list_tabpages() == 1 then
        for _, buf in ipairs(vim.api.nvim_list_bufs()) do
            if vim.api.nvim_buf_is_loaded(buf) and vim.bo[buf].buftype == "terminal"
                and not vim.tbl_contains(saved, buf)
            then
                table.insert(saved, buf)
            end
        end
    end

    local terminal_wins = {}
    local split_count = 0

    for _, win in ipairs(vim.api.nvim_tabpage_list_wins(tab)) do
        if vim.api.nvim_win_get_config(win).relative == "" then
            split_count = split_count + 1
            local buf = vim.api.nvim_win_get_buf(win)

            if vim.bo[buf].buftype == "terminal" then
                table.insert(terminal_wins, win)
                vim.bo[buf].bufhidden = "hide"
                if not vim.tbl_contains(saved, buf) then
                    table.insert(saved, buf)
                end
            end
        end
    end

    if #terminal_wins > 0 then
        vim.t[tab].toggle_terminal_buffers = saved

        local keep
        if #terminal_wins == split_count then
            keep = terminal_wins[1]
            vim.api.nvim_set_current_win(keep)
            vim.cmd.enew()
        end

        for _, win in ipairs(terminal_wins) do
            if win ~= keep then
                vim.api.nvim_win_hide(win)
            end
        end
        return
    end

    saved = vim.tbl_filter(function(buf)
        return vim.api.nvim_buf_is_loaded(buf) and vim.bo[buf].buftype == "terminal"
    end, saved)
    vim.t[tab].toggle_terminal_buffers = saved

    if #saved == 0 then
        vim.cmd("botright 12new")
        vim.cmd.terminal()
    else
        for index, buf in ipairs(saved) do
            vim.cmd(index == 1 and "botright 12split" or "rightbelow vsplit")
            vim.api.nvim_win_set_buf(0, buf)
        end
    end

    vim.cmd.startinsert()
end, { desc = "Toggle terminal splits" })

vim.keymap.set("n", "<leader>tn", function()
    local split = "botright 12new"
    for _, win in ipairs(vim.api.nvim_tabpage_list_wins(0)) do
        local buf = vim.api.nvim_win_get_buf(win)
        if vim.api.nvim_win_get_config(win).relative == "" and vim.bo[buf].buftype == "terminal" then
            vim.api.nvim_set_current_win(win)
            split = "rightbelow vnew"
            break
        end
    end

    vim.cmd(split)
    vim.cmd.terminal()
    vim.cmd.startinsert()
end, { desc = "Open a new terminal session" })

-- Jump history
vim.keymap.set("n", "<leader>jb", "<C-o>", { desc = "Jump back" })
vim.keymap.set("n", "<leader>jf", "<C-i>", { desc = "Jump forward" })

-- Diagnostics
vim.keymap.set("n", "<leader>dd", vim.diagnostic.open_float, {
    desc = "Show line diagnostics",
})
vim.keymap.set("n", "<leader>dl", "<cmd>!npm run lint -- %:S<cr>", {
    desc = "Lint current file with npm",
})

-- Completion
vim.keymap.set("i", "<Tab>", function()
    if vim.fn.pumvisible() == 0 then
        return "<Tab>"
    end

    if vim.fn.complete_info({ "selected" }).selected == -1 then
        return "<C-n><C-y>"
    end

    return "<C-y>"
end, { expr = true, desc = "Accept completion or indent" })

-- LSP

vim.opt.completeopt:append({ "noselect", "menuone" })

local function completion_context()
    local row, column = unpack(vim.api.nvim_win_get_cursor(0))
    local before = vim.api.nvim_get_current_line():sub(1, column)
    local prefix = vim.fn.matchstr(before, [[\k*$]])
    local leader = before:sub(1, #before - #prefix)

    if vim.fn.strchars(prefix) < 3
        and not vim.endswith(leader, ".")
        and not vim.endswith(leader, "::")
        and not vim.endswith(leader, "->")
    then
        return false
    end

    local captures = vim.treesitter.get_captures(0, { row - 1, column - 1 })
    for index = #captures, 1, -1 do
        local name = captures[index].capture
        if name == "none" then
            return true -- Tree-sitter a resetat highlight-ul șirului, de exemplu în ${...}.
        end
        if name:match("^string") or name:match("^comment") or name == "character" then
            return false
        end
    end

    local syntax = vim.fn.synIDattr(vim.fn.synID(row, column, 1), "name"):lower()
    return not (syntax:find("string") or syntax:find("comment") or syntax:find("character"))
end

local completion_group = vim.api.nvim_create_augroup("UserCompletion", { clear = true })
local manual_completion = false

vim.api.nvim_create_autocmd("InsertCharPre", {
    group = completion_group,
    callback = function(event)
        local char = vim.v.char
        if vim.fn.match(char, [[^\k$]]) < 0 and char ~= "." and char ~= ":" and char ~= ">" then
            return
        end

        vim.schedule(function()
            if vim.api.nvim_get_current_buf() == event.buf and vim.fn.mode() == "i"
                and #vim.lsp.get_clients({ bufnr = event.buf, method = "textDocument/completion" }) > 0
                and completion_context()
            then
                manual_completion = false
                vim.lsp.completion.get()
            end
        end)
    end,
})

vim.api.nvim_create_autocmd("CompleteChanged", {
    group = completion_group,
    callback = function(event)
        vim.schedule(function()
            if not manual_completion and vim.api.nvim_get_current_buf() == event.buf
                and vim.fn.pumvisible() == 1 and not completion_context()
            then
                vim.api.nvim_input("<C-e>")
            end
        end)
    end,
})

vim.api.nvim_create_autocmd({ "CompleteDone", "InsertLeave" }, {
    group = completion_group,
    callback = function()
        manual_completion = false
    end,
})

vim.keymap.set("i", "<C-Space>", function()
    manual_completion = true
    vim.lsp.completion.get()
end, { desc = "Request LSP completion" })

-- Set up each buffer when a language server attaches.
vim.api.nvim_create_autocmd("LspAttach", {
    group = vim.api.nvim_create_augroup("UserLspSetup", { clear = true }),
    callback = function(event)
        local client = vim.lsp.get_client_by_id(event.data.client_id)
        if not client then
            return
        end

        if client:supports_method("textDocument/definition", event.buf) then
            vim.keymap.set("n", "gd", vim.lsp.buf.definition, {
                buffer = event.buf,
                desc = "Go to definition",
            })
        end

        if client.name == "pyright" then
            vim.keymap.set("i", ":", function()
                if vim.fn.complete_info({ "mode" }).mode ~= "" then
                    return "<C-e>:"
                end
                return ":"
            end, { buffer = event.buf, expr = true })
        end

        if client:supports_method("textDocument/completion", event.buf) then
            if client:supports_method("textDocument/completion", event.buf) then
                vim.lsp.completion.enable(true, client.id, event.buf)
            end
        end
    end,
})

-- Python
vim.lsp.config("pyright", {
    cmd = { "pyright-langserver", "--stdio" },
    filetypes = { "python" },
    root_markers = { { "pyrightconfig.json", "pyproject.toml" }, ".git" },
})
vim.lsp.enable("pyright")

-- TypeScript and JavaScript
vim.lsp.config("ts_ls", {
    cmd = { "typescript-language-server", "--stdio" },
    filetypes = { "javascript", "javascriptreact", "typescript", "typescriptreact" },
    root_markers = { { "tsconfig.json", "jsconfig.json" }, "package.json", ".git" },
})
vim.lsp.enable("ts_ls")

-- Clangd configuration
local function setup_clangd_config()
    local config_home = vim.env.XDG_CONFIG_HOME
        or vim.fn.expand("~/.config")

    local config_dir = config_home .. "/clangd"
    local config_file = config_dir .. "/config.yaml"

    -- Preserve existing user configuration.
    if vim.uv.fs_lstat(config_file) then
        return
    end

    vim.fn.mkdir(config_dir, "p")

    local config = {
        "# Clangd configuration",
        "",
        "Completion:",
        "    ArgumentLists: Delimiters",
        "",
        "# Additional configuration",
    }

    vim.fn.writefile(config, config_file)
end

setup_clangd_config()

-- C and C++ language server
vim.lsp.config("clangd", {
    cmd = { "clangd" },
    filetypes = { "c", "cpp" },
    root_markers = { ".clangd", "compile_commands.json", ".git" },
    on_attach = function(_, bufnr)
        vim.keymap.set("n", "gd", vim.lsp.buf.definition, {
            buffer = bufnr,
            desc = "Go to definition",
        })
    end,
})
vim.lsp.enable("clangd")

vim.api.nvim_set_hl(0, "@lsp.type.macro.cpp", { link = "Macro" })

-- Format with clangd
vim.keymap.set("n", "<leader>f", function()
    vim.lsp.buf.format({ bufnr = bufnr, name = "clangd" })
end, {
    buffer = bufnr,
    desc = "Format buffer",
})

-- Arduino language server
local arduino_config = vim.fn.expand("~/.arduino15/arduino-cli.yaml")

if vim.fn.executable("arduino-cli") == 1
    and vim.fn.executable("arduino-language-server") == 1
    and vim.fn.executable("clangd") == 1
then
    -- Initialize Arduino CLI configuration if missing.
    if vim.fn.filereadable(arduino_config) == 0 then
        local result = vim.system({
            "arduino-cli", "config", "init",
            "--dest-file", arduino_config,
        }, { text = true }):wait()

        if result.code ~= 0 then
            vim.notify(result.stderr, vim.log.levels.ERROR)
        end
    end

    if vim.fn.filereadable(arduino_config) == 1 then
        vim.lsp.config("arduino_language_server", {
            cmd = {
                "arduino-language-server",
                "-cli-config", arduino_config,
            },

            filetypes = { "arduino" },
            root_markers = { "sketch.yaml" },
            workspace_required = true,

            -- Disable unsupported semantic token capabilities.
            capabilities = {
                textDocument = {
                    semanticTokens = vim.NIL,
                    completion = {
                        completionItem = {
                            insertReplaceSupport = false,
                        },
                    },
                },
                workspace = {
                    semanticTokens = {
                        refreshSupport = false,
                    },
                },
            },

            -- Normalize invalid completion responses.
            on_init = function(client)
                local request = client.request

                client.request = function(self, method, params, handler, bufnr)
                    if method == "textDocument/completion" and handler then
                        local original_handler = handler

                        handler = function(err, result, ctx, config)
                            if type(result) == "table"
                                and result.items == vim.NIL
                            then
                                result.items = {}
                            end

                            return original_handler(err, result, ctx, config)
                        end
                    end

                    return request(self, method, params, handler, bufnr)
                end
            end,
        })

        vim.lsp.enable("arduino_language_server")
    end
end

-- Obsidian Red colorscheme

vim.opt.termguicolors = true
vim.o.background = "dark"

vim.cmd("highlight clear")

if vim.fn.exists("syntax_on") == 1 then
    vim.cmd("syntax reset")
end

vim.g.colors_name = "obsidian-red"

local function hl(groups, opts)
    if type(groups) == "string" then
        groups = { groups }
    end

    for _, group in ipairs(groups) do
        vim.api.nvim_set_hl(0, group, opts)
    end
end

-- =========================================================
-- Editor
-- =========================================================

hl("Normal",       { fg = "#D4D4D4", bg = "#000000" })
hl("LineNr",       { fg = "#999999" })
hl("CursorLineNr", { fg = "#FE4D4D" })
hl("CursorLine",   { bg = "#222222" })
hl("Cursor",       { fg = "#000000", bg = "#E5E5E5" })
hl("Visual",       { bg = "#38465B" })

-- Completion menu
hl("Pmenu",         { fg = "#D4D4D4", bg = "#292929" })
hl("PmenuSel",      { fg = "#E5E5E5", bg = "#752428" })
hl("PmenuMatch",    { fg = "#FE4D4D", bold = true })
hl("PmenuMatchSel", { fg = "#E5E5E5", bold = true })
vim.opt.pumborder = "rounded"
hl("PmenuBorder", { fg = "#FFFFFF", bg = "#000000" })

-- File explorer
hl("directoryDirectory",      { fg = "#E88B8B", bold = true })
hl("DirectoryHiddenDir",      { fg = "#A97378", bold = true })
hl("DirectoryHiddenFile",     { fg = "#8D7477" })
hl("DirectoryTypeScriptExt",  { fg = "#E8A6A6" })
hl("DirectoryJavaScriptExt",  { fg = "#D9938B" })
hl("DirectoryConfigExt",      { fg = "#C09A96" })
hl("DirectoryMarkdownExt",    { fg = "#B49A9D" })

-- Mode indicator
hl("ModeMsg", { fg = "#FE4D4D", bold = false })

hl("StatusLine", {
    fg = "#C8C8C8",
    bg = "#292929",
})

hl({
    "TabLine",
    "TabLineFill",
    "TabLineSel",
}, {
    fg = "#C8C8C8",
    bg = "#292929",
})

hl({
    "Search",
    "IncSearch",
}, {
    fg = "#D4D4D4",
    bg = "#752428",
})

-- =========================================================
-- Comments
-- =========================================================

hl({
    "Comment",
    "@comment",
    "@lsp.type.comment",
}, {
    fg = "#747474",
    italic = true,
})

hl("@comment.documentation", {
    fg = "#969696",
    italic = true,
})

hl({
    "Todo",
    "@comment.todo",
    "@comment.warning",
}, {
    fg = "#FE4D4D",
    bold = true,
})

-- =========================================================
-- Keywords
-- =========================================================

-- General keywords
hl({
    "Keyword",
    "@keyword",
    "@lsp.type.keyword",
}, {
    fg = "#FE4D4D",
})

-- Conditionals
hl({
    "Conditional",
    "@keyword.conditional",
}, {
    fg = "#FE4D4D",
})

-- Loops
hl({
    "Repeat",
    "@keyword.repeat",
}, {
    fg = "#FE4D4D",
})

-- Return statements
hl("@keyword.return", {
    fg = "#FE4D4D",
})

-- Modifiers
hl({
    "@keyword.modifier",
    "@lsp.type.modifier",
}, {
    fg = "#E88B8B",
})

-- Exceptions
hl({
    "Exception",
    "@keyword.exception",
}, {
    fg = "#FE4D4D",
})

-- Imports and includes
hl({
    "Include",
    "@keyword.import",
}, {
    fg = "#E88B8B",
})

-- Storage classes and qualifiers
hl({
    "StorageClass",
    "@keyword.storage",
    "@type.qualifier",
}, {
    fg = "#E88B8B",
})

-- Preprocessor directives
hl({
    "PreProc",
    "@keyword.directive",
    "@keyword.directive.define",
}, {
    fg = "#E88B8B",
})

-- =========================================================
-- Literals
-- =========================================================

-- Strings
hl({
    "String",
    "@string",
    "@lsp.type.string",
}, {
    fg = "#C4B49A",
})

-- Escape sequences
hl("@string.escape", {
    fg = "#E8C39E",
})

-- Characters
hl({
    "Character",
    "@character",
}, {
    fg = "#C4B49A",
})

-- Integers
hl({
    "Number",
    "@number",
    "@lsp.type.number",
}, {
    fg = "#D4A0A0",
})

-- Floating-point numbers
hl({
    "Float",
    "@number.float",
}, {
    fg = "#D4A0A0",
})

-- Booleans
hl({
    "Boolean",
    "@boolean",
}, {
    fg = "#E88B8B",
})

-- Null, None, nil and built-in constants
hl("@constant.builtin", {
    fg = "#E88B8B",
})

-- =========================================================
-- Identifiers
-- =========================================================

-- Constants
hl({
    "Constant",
    "@constant",
    "@lsp.typemod.variable.readonly",
}, {
    fg = "#E8A6A6",
})

-- Variables
hl({
    "@variable",
    "@lsp.type.variable",
}, {
    fg = "#D4D4D4",
})

-- Built-in variables
hl("@variable.builtin", {
    fg = "#A5B5C7",
})

-- Parameters
hl({
    "@variable.parameter",
    "@lsp.type.parameter",
}, {
    fg = "#B8B8B8",
})

-- Properties and fields
hl({
    "@variable.member",
    "@property",
    "@lsp.type.property",
}, {
    fg = "#B5BFCA",
})

-- Namespaces and modules
hl({
    "@module",
    "@lsp.type.namespace",
}, {
    fg = "#A5B5C7",
})

-- =========================================================
-- Types
-- =========================================================

-- Types and aliases
hl({
    "Type",
    "@type",
    "@lsp.type.type",
}, {
    fg = "#A5B5C7",
})

-- Primitive types
hl({
    "@type.builtin",
    "@lsp.typemod.type.defaultLibrary",
}, {
    fg = "#A5B5C7",
})

-- Classes
hl("@lsp.type.class", {
    fg = "#A5B5C7",
})

-- Structures
hl({
    "Structure",
    "@lsp.type.struct",
}, {
    fg = "#A5B5C7",
})

-- Interfaces
hl("@lsp.type.interface", {
    fg = "#B8C8D8",
})

-- Enumerations
hl("@lsp.type.enum", {
    fg = "#A5B5C7",
})

-- Enumeration members
hl("@lsp.type.enumMember", {
    fg = "#E8A6A6",
})

-- Generic type parameters
hl("@lsp.type.typeParameter", {
    fg = "#C4B49A",
})

-- =========================================================
-- Functions and methods
-- =========================================================

-- Function declarations
hl({
    "Function",
    "@function",
    "@lsp.typemod.function.declaration",
    "@lsp.typemod.function.definition",
}, {
    fg = "#E4DDD5",
})

-- Function calls
hl({
    "@function.call",
    "@lsp.type.function",
}, {
    fg = "#C8C0B8",
})

-- Method declarations
hl({
    "@function.method",
    "@lsp.typemod.method.declaration",
    "@lsp.typemod.method.definition",
}, {
    fg = "#E4DDD5",
})

-- Method calls
hl({
    "@function.method.call",
    "@lsp.type.method",
}, {
    fg = "#C8C0B8",
})

-- Built-in functions
hl({
    "@function.builtin",
    "@lsp.typemod.function.defaultLibrary",
}, {
    fg = "#B8C8D8",
})

-- Constructors
hl("@constructor", {
    fg = "#A5B5C7",
})

-- Macros
hl({
    "Macro",
    "@function.macro",
    "@lsp.type.macro",
}, {
    fg = "#E88B8B",
})

-- Decorators and attributes
hl({
    "@attribute",
    "@lsp.type.decorator",
}, {
    fg = "#E88B8B",
})

-- =========================================================
-- Operators and punctuation
-- =========================================================

-- Operators
hl({
    "Operator",
    "@operator",
    "@lsp.type.operator",
}, {
    fg = "#A0A0A0",
})

-- Brackets and braces
hl("@punctuation.bracket", {
    fg = "#D4D4D4",
})

-- Delimiters
hl({
    "Delimiter",
    "@punctuation.delimiter",
}, {
    fg = "#858585",
})

-- Special punctuation
hl({
    "@punctuation.special",
    "@character.special",
}, {
    fg = "#E88B8B",
})

-- =========================================================
-- Diagnostics
-- =========================================================

hl("DiagnosticError", { fg = "#FF3333" })
hl("DiagnosticWarn",  { fg = "#D9AD60" })
hl("DiagnosticInfo",  { fg = "#8CAAC8" })
hl("DiagnosticHint",  { fg = "#808080" })
hl("DiagnosticOk",    { fg = "#8CA88A" })

hl("DiagnosticUnderlineError", {
    sp = "#FF3333",
    undercurl = true,
})

hl("DiagnosticUnderlineWarn", {
    sp = "#D9AD60",
    undercurl = true,
})

hl("DiagnosticUnderlineInfo", {
    sp = "#8CAAC8",
    undercurl = true,
})

hl("DiagnosticUnderlineHint", {
    sp = "#808080",
    undercurl = true,
})
