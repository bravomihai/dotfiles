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
    { src = "https://github.com/nvim-treesitter/nvim-treesitter", version = "main" },
    { src = "https://github.com/lewis6991/gitsigns.nvim" },
})

require("mini.pick").setup()
require("gitsigns").setup()

-- Tree-sitter highlighting
vim.api.nvim_create_autocmd("FileType", {
    group = vim.api.nvim_create_augroup("UserTreesitter", { clear = true }),
    pattern = { "typescript", "typescriptreact" },
    callback = function(event)
        local lang = vim.treesitter.language.get_lang(event.match)
        if lang and vim.treesitter.language.add(lang) then
            vim.treesitter.start(event.buf, lang)
        end
    end,
})

-- Global keymaps

-- Search and buffers
vim.keymap.set("n", "<leader>ff", "<cmd>Pick files<cr>", { desc = "Find files" })
vim.keymap.set("n", "<leader>fg", "<cmd>Pick grep_live<cr>", { desc = "Search file contents" })
vim.keymap.set("n", "<leader>fb", "<cmd>Pick buffers<cr>", { desc = "Find open buffers" })
vim.keymap.set("n", "<leader><leader>", "<cmd>b#<cr>", { desc = "Switch to alternate buffer" })

-- Window splits
vim.keymap.set("n", "<leader>sw", "<cmd>leftabove split<cr>", { desc = "Split above" })
vim.keymap.set("n", "<leader>sa", "<cmd>leftabove vsplit<cr>", { desc = "Split left" })
vim.keymap.set("n", "<leader>ss", "<cmd>rightbelow split<cr>", { desc = "Split below" })
vim.keymap.set("n", "<leader>sd", "<cmd>rightbelow vsplit<cr>", { desc = "Split right" })

-- Window navigation
vim.keymap.set("n", "<leader>ww", "<cmd>wincmd k<cr>", { desc = "Focus window above" })
vim.keymap.set("n", "<leader>wa", "<cmd>wincmd h<cr>", { desc = "Focus window left" })
vim.keymap.set("n", "<leader>ws", "<cmd>wincmd j<cr>", { desc = "Focus window below" })
vim.keymap.set("n", "<leader>wd", "<cmd>wincmd l<cr>", { desc = "Focus window right" })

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

-- LSP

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

        if client:supports_method("textDocument/completion", event.buf) then
            vim.lsp.completion.enable(true, client.id, event.buf, {
                autotrigger = true,
            })
        end
    end,
})

-- TypeScript and JavaScript
vim.lsp.config("ts_ls", {
    cmd = { "typescript-language-server", "--stdio" },
    filetypes = { "javascript", "javascriptreact", "typescript", "typescriptreact" },
    root_markers = { { "tsconfig.json", "jsconfig.json" }, "package.json", ".git" },
})

vim.lsp.enable("ts_ls")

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

vim.api.nvim_set_hl(0, "@lsp.type.macro.cpp", { link = "Function" })

-- Format with clangd
vim.keymap.set("n", "<leader>f", function()
    vim.lsp.buf.format({ bufnr = bufnr, name = "clangd" })
end, {
    buffer = bufnr,
    desc = "Format buffer",
})
