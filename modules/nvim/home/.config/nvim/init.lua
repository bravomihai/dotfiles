local features = dofile(vim.fn.stdpath("config") .. "/dotfiles_options.lua")

-- Editor settings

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
if features.clipboard then vim.opt.clipboard:append("unnamedplus") end

-- A headless server only needs the editor settings above.
if features.minimal then return end

-- Plugins

-- Runs before vim.pack.add so the hook also fires on first install.
vim.api.nvim_create_autocmd("PackChanged", {
    group = vim.api.nvim_create_augroup("UserPackHooks", { clear = true }),
    callback = function(event)
        local data = event.data
        if data.spec.name == "markdown-preview.nvim" and (data.kind == "install" or data.kind == "update") then
            -- Fetch the prebuilt preview server so Node is not needed at runtime.
            vim.system({ "sh", "install.sh" }, { cwd = data.path .. "/app" }):wait()
        end
    end,
})

vim.pack.add({
    { src = "https://github.com/nvim-mini/mini.pick", version = "stable" },
    { src = "https://github.com/nvim-mini/mini.pairs", version = "stable" },
    { src = "https://github.com/nvim-treesitter/nvim-treesitter", version = "main" },
    { src = "https://github.com/lewis6991/gitsigns.nvim" },
    { src = "https://github.com/OXY2DEV/markview.nvim" },
    { src = "https://github.com/folke/snacks.nvim" },
})

require("mini.pick").setup()
require("mini.pairs").setup()
require("gitsigns").setup()

-- Markdown renders in the buffer; the node under the cursor stays raw in normal mode.
require("markview").setup({
    preview = {
        hybrid_modes = { "n" },
        linewise_hybrid_mode = true,
    },
})

-- Images and mermaid diagrams render inline through the kitty graphics protocol.
require("snacks").setup({
    image = { enabled = true },
})

-- The browser preview is a fallback, so it loads on the first markdown buffer.
vim.pack.add({
    { src = "https://github.com/iamcco/markdown-preview.nvim" },
}, { load = function() end })

vim.api.nvim_create_autocmd("FileType", {
    group = vim.api.nvim_create_augroup("UserMarkdownPlugins", { clear = true }),
    pattern = "markdown",
    once = true,
    callback = function()
        vim.cmd.packadd("markdown-preview.nvim")
    end,
})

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

-- Navigation and terminal panel
do
    local api = vim.api
    local win, buf = api.nvim_get_current_win, api.nvim_get_current_buf
    local function terminal(b)
        return vim.bo[b or 0].buftype == "terminal"
    end

    local group = api.nvim_create_augroup("TerminalPanel", { clear = true })
    api.nvim_create_autocmd("TermOpen", {
        group = group,
        callback = function(ev)
            vim.bo[ev.buf].bufhidden = "hide"
            vim.b[ev.buf].panel_tab = api.nvim_get_current_tabpage()
        end,
    })

    local function sessions()
        local tab = api.nvim_get_current_tabpage()
        return vim.tbl_filter(function(b)
            if not api.nvim_buf_is_loaded(b) or not terminal(b) then return false end
            local owner = vim.b[b].panel_tab
            return owner == tab or not owner or not api.nvim_tabpage_is_valid(owner)
        end, api.nvim_list_bufs())
    end

    local function visible(b)
        for _, w in ipairs(api.nvim_tabpage_list_wins(0)) do
            if api.nvim_win_get_config(w).relative == "" and terminal(api.nvim_win_get_buf(w))
                and (not b or api.nvim_win_get_buf(w) == b) then return w end
        end
    end

    -- A TUI may leave the shell title unchanged. Linux reports the foreground
    -- process group in field 8 of /proc/<pid>/stat, after the parenthesized name.
    local function foreground_name(b)
        local pid = vim.fn.jobpid(vim.bo[b].channel)
        local stat = vim.fn.readfile("/proc/" .. pid .. "/stat", "", 1)[1]
        local group_id = stat:match("^%d+ %(.+%) %S+ %S+ %S+ %S+ %S+ (%d+)")
        if not group_id then return end
        local name = vim.fn.readfile("/proc/" .. group_id .. "/comm", "", 1)[1]
        if name and name ~= "" then return vim.fn.strtrans(name) end
    end

    local refreshing = false
    local function refresh_names()
        if not visible() then
            refreshing = false
            return
        end
        local changed = false
        for _, b in ipairs(sessions()) do
            -- A process can exit between the two reads.
            local ok, name = pcall(foreground_name, b)
            if not ok then name = nil end
            if vim.b[b].panel_name ~= name then
                vim.b[b].panel_name = name
                changed = true
            end
        end
        if changed then vim.cmd("redrawstatus!") end
        vim.defer_fn(refresh_names, 500)
    end

    function _G.TerminalPanelBar()
        local entries = {}
        local current = buf()
        for i, b in ipairs(sessions()) do
            local name = vim.b[b].panel_name or vim.fn.fnamemodify(api.nvim_buf_get_name(b), ":t")
            local label = i .. ": " .. name:gsub("%%", "%%%%")
            if b == current then
                entries[i] = "%#TerminalPanelActive#[" .. label .. "]%*"
            else
                entries[i] = "%#TerminalPanelInactive#" .. label .. "%*"
            end
        end
        return table.concat(entries, "   ")
    end
    api.nvim_create_autocmd({ "BufWinEnter", "WinEnter", "TermOpen", "TermEnter" }, {
        group = group,
        callback = function()
            if terminal() then
                if not refreshing and vim.fn.isdirectory("/proc/self") == 1 then
                    refreshing = true
                    vim.schedule(refresh_names)
                end
                vim.opt_local.number = false
                vim.opt_local.relativenumber = false
                vim.wo.winbar = "%{%v:lua.TerminalPanelBar()%}"
            elseif vim.wo.winbar:find("TerminalPanelBar", 1, true) then
                vim.wo.winbar = ""
            end
        end,
    })

    -- Keep split geometry separate from the list of live sessions.
    local function snapshot(node, windows)
        local kind, value = unpack(node)
        if kind == "leaf" then
            local b = api.nvim_win_get_buf(value)
            if not terminal(b) then return end
            table.insert(windows, value)
            return { buffer = b, width = api.nvim_win_get_width(value),
                height = api.nvim_win_get_height(value), active = value == win() }
        end
        local children = {}
        for _, child in ipairs(value) do
            local item = snapshot(child, windows)
            if item then table.insert(children, item) end
        end
        if #children <= 1 then return children[1] end
        return { kind = kind, children = children }
    end

    local function restore(node, sizes)
        if node.buffer then
            if not api.nvim_buf_is_loaded(node.buffer) or not terminal(node.buffer) then
                api.nvim_win_hide(0)
                return
            end
            api.nvim_win_set_buf(0, node.buffer)
            node.win = win()
            table.insert(sizes, node)
            return
        end
        -- Make sibling windows before subdividing them into nested splits.
        local targets = { win() }
        for i = 2, #node.children do
            vim.cmd(node.kind == "row" and "rightbelow vsplit" or "rightbelow split")
            targets[i] = win()
        end
        for i, child in ipairs(node.children) do
            api.nvim_set_current_win(targets[i])
            restore(child, sizes)
        end
    end

    local function open_panel(create)
        local layout = vim.t.panel_layout
        vim.t.panel_layout = nil
        vim.cmd("botright 12split")
        local sizes = {}
        if layout then restore(layout, sizes) end
        if #sizes == 0 then
            if layout then vim.cmd("botright 12split") end
            local b = sessions()[1]
            if b and not create then api.nvim_win_set_buf(0, b) else vim.cmd.terminal() end
            return
        end
        local focus = sizes[1].win
        for i = #sizes, 1, -1 do
            local item = sizes[i]
            api.nvim_win_set_height(item.win, item.height)
            api.nvim_win_set_width(item.win, item.width)
            if item.active then focus = item.win end
        end
        api.nvim_set_current_win(focus)
        if create then vim.cmd.terminal() end
    end

    local function toggle()
        local windows = {}
        local layout = snapshot(vim.fn.winlayout(), windows)
        if not layout then return open_panel() end
        vim.t.panel_layout = layout
        for _, w in ipairs(windows) do
            if vim.fn.winnr("$") == 1 then
                vim.cmd.enew()
            else
                api.nvim_win_hide(w)
            end
        end
        local editor = vim.t.last_editor
        if editor and api.nvim_win_is_valid(editor) then api.nvim_set_current_win(editor) end
    end

    local function new_terminal()
        local w = terminal() and win() or visible()
        if not w then return open_panel(true) end
        api.nvim_set_current_win(w)
        vim.cmd.terminal()
    end

    local function cycle(step)
        local in_shell = terminal()
        local list = in_shell and sessions() or vim.tbl_filter(function(b)
            return vim.bo[b].buflisted and vim.bo[b].buftype == ""
        end, api.nvim_list_bufs())
        if #list == 0 then return end
        local i = vim.fn.index(list, buf())
        if i < 0 and step < 0 then i = 0 end
        local target = list[(i + step) % #list + 1]
        local w = in_shell and visible(target)
        if w then api.nvim_set_current_win(w) else vim.cmd.buffer(target) end
    end

    local function update()
        if vim.bo.buftype ~= "" or not vim.bo.modified or api.nvim_buf_get_name(0) == "" then
            return true
        end
        local ok, err = pcall(vim.cmd.update)
        if not ok then vim.notify(err, vim.log.levels.ERROR) end
        return ok
    end

    -- Leave text input before running a command, keeping the editor's last mode.
    local function map(lhs, desc, action, opts)
        opts = opts or {}
        local modes = opts.shell and { "n", "x", "i", "t" } or { "n", "x", "i" }
        for _, mode in ipairs(modes) do
            local plug = "<Plug>(Nav-" .. desc:gsub(" ", "-") .. "-" .. mode .. ")"
            local escape = mode == "n" and "" or [[<C-\><C-n>]]
            vim.keymap.set(mode, lhs, escape .. plug, { desc = desc })
            vim.keymap.set("n", plug, function()
                local from_term = terminal()
                if not from_term then
                    vim.w.nav_insert = mode == "i"
                    if mode == "i" then
                        vim.b.nav_cursor = { normal = api.nvim_win_get_cursor(0),
                            insert = api.nvim_buf_get_mark(0, "^") }
                    else
                        vim.b.nav_cursor = nil
                    end
                    vim.t.last_editor = win()
                end
                if not opts.no_save and not update() then return end
                action()
                if terminal() then
                    if opts.resume then vim.cmd.startinsert() end
                elseif opts.resume and (from_term and vim.w.nav_insert or mode == "i") then
                    local cursor = vim.b.nav_cursor
                    local at_end = false
                    if cursor and vim.deep_equal(cursor.normal, api.nvim_win_get_cursor(0))
                        and cursor.insert[1] == cursor.normal[1] then
                        at_end = cursor.insert[2] >= #api.nvim_get_current_line()
                        if not at_end then api.nvim_win_set_cursor(0, cursor.insert) end
                    end
                    vim.cmd.startinsert({ bang = at_end })
                end
            end, { desc = desc })
        end
    end

    local nav = { shell = true, resume = true }
    map("<M-,>", "Previous buffer", function() cycle(-1) end, nav)
    map("<M-.>", "Next buffer", function() cycle(1) end, nav)
    map("<M-Space>", "Alternate buffer", function()
        local alt = vim.fn.bufnr("#")
        if alt > 0 and terminal(alt) == terminal() then vim.cmd.buffer(alt) end
    end, { resume = true })

    for arrow, direction in pairs({ Up = "k", Down = "j", Left = "h", Right = "l" }) do
        map("<M-" .. arrow .. ">", "Focus " .. arrow, function() vim.cmd.wincmd(direction) end, nav)
    end
    for key, split in pairs({ w = "leftabove split", a = "leftabove vsplit",
        s = "rightbelow split", d = "rightbelow vsplit" }) do
        map("<M-s><M-" .. key .. ">", "Split " .. key, function()
            local shell = terminal()
            vim.cmd(split)
            if shell then vim.cmd.terminal() end
        end, nav)
    end
    vim.keymap.set("t", "<Esc>", [[<C-\><C-n>]], { desc = "Exit terminal mode" })
    map("<C-`>", "Toggle terminal panel", toggle, nav)
    map("<M-CR>", "New terminal", new_terminal, nav)

    map("<M-j><M-b>", "Jump back", function() vim.cmd.normal({ vim.keycode("<C-o>"), bang = true }) end, nav)
    map("<M-j><M-f>", "Jump forward", function() vim.cmd.normal({ vim.keycode("<C-i>"), bang = true }) end, nav)
    map("<M-d><M-d>", "Show diagnostics", vim.diagnostic.open_float, { no_save = true })
    if features.typescript then
        map("<M-d><M-l>", "Lint file", function() vim.cmd("!npm run lint -- %:S") end)
    end

    -- Only Alt+f waits 400 ms. Leave timeoutlen and shell Readline bindings alone.
    local picks = {
        [vim.keycode("<M-f>")] = "files",
        [vim.keycode("<M-g>")] = "grep_live",
        [vim.keycode("<M-b>")] = "buffers",
    }
    map("<M-f>", "Find or format", function()
        local key, origin = nil, buf()
        vim.wait(400, function()
            key = vim.fn.getcharstr(0)
            return key ~= ""
        end, 10)
        if buf() ~= origin then return end
        if picks[key] then
            if update() then vim.cmd("Pick " .. picks[key]) end
        elseif key and key ~= "" then
            api.nvim_feedkeys(key, "mi", false)
        elseif #vim.lsp.get_clients({ bufnr = 0, name = "clangd" }) > 0 then
            vim.lsp.buf.format({ bufnr = 0, name = "clangd" })
        end
    end, { no_save = true })
end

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
if features.python and vim.fn.executable("pyright-langserver") == 1 then vim.lsp.enable("pyright") end

-- TypeScript and JavaScript
vim.lsp.config("ts_ls", {
    cmd = { "typescript-language-server", "--stdio" },
    filetypes = { "javascript", "javascriptreact", "typescript", "typescriptreact" },
    root_markers = { { "tsconfig.json", "jsconfig.json" }, "package.json", ".git" },
})
if features.typescript and vim.fn.executable("typescript-language-server") == 1 then vim.lsp.enable("ts_ls") end

-- Clangd configuration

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
if features.cpp and vim.fn.executable("clangd") == 1 then vim.lsp.enable("clangd") end

vim.api.nvim_set_hl(0, "@lsp.type.macro.cpp", { link = "Macro" })

-- Arduino language server
local arduino_config = vim.fn.expand("~/.arduino15/arduino-cli.yaml")

if features.arduino and vim.fn.executable("arduino-cli") == 1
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

-- Terminal panel
hl("TerminalPanelActive",   { fg = "#FE4D4D", bold = true })
hl("TerminalPanelInactive", { fg = "#FF8A7A" })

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
