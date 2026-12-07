# Feature: menus

On a real terminal every radio and checkbox is driven with the arrow keys:
↑/↓ move, Enter chooses (radio) or confirms (checkbox), Space toggles, number
keys still work, `c` adds a custom value where custom values are allowed, Esc
cancels like Ctrl-C. The menu redraws in place and collapses to one summary
line when answered. Anywhere else (piped input, `--yes`, Claude driving it,
TERM=dumb, ANT_PEER_REVIEW_PLAIN=1) the numbered prompts stay as they are.

```gherkin
Feature: menus
  @S-menus-001
  Scenario: arrow down then Enter chooses the second radio option
    Given a radio with options "audit" and "drafting" and default "audit"
    When  the keys Down, Enter are pressed
    Then  the answer is "drafting"

  @S-menus-002
  Scenario: Space and number keys toggle a checkbox, Enter confirms
    Given a checkbox with options opus, sonnet, fable and opus ticked
    When  the keys Down, Space, "3", Enter are pressed
    Then  the answer is ["opus", "sonnet", "fable"]

  @S-menus-003
  Scenario: c adds a custom value and ticks it
    Given an audience checkbox that allows custom values
    When  "c" is pressed, "regulators" is typed and Enter is pressed twice
    Then  the answer is ["custom:regulators"]

  @S-menus-004
  Scenario: confirming with too few ticks shows the reason and stays in the menu
    Given a checkbox that needs at least 2 ticks with only opus ticked
    When  Enter is pressed, then Down, Space, Enter
    Then  the reason is shown once and the answer is ["opus", "sonnet"]

  @S-menus-005
  Scenario: the menu collapses to one summary line when answered
    Given a radio titled "Purpose:"
    When  an option is chosen
    Then  the drawn menu is erased and "? Purpose: Audit" is printed in its place

  @S-menus-006
  Scenario: Esc cancels like Ctrl-C
    When  Esc is pressed in a menu
    Then  KeyboardInterrupt is raised

  @S-menus-007
  Scenario: wide labels are cut to the terminal width by display width
    Given a terminal 20 columns wide and a label of 30 CJK characters
    When  the menu is drawn
    Then  every drawn line is at most 20 columns wide

  @S-menus-008
  Scenario: a real pseudo-terminal drives the CLI with arrow keys
    Given the CLI running in a pty with a saved config
    When  Down, Enter is sent at the purpose question
    Then  the run's intake purpose is "drafting"

  @S-menus-009
  Scenario: a long checkbox shows 10 rows a page and keeps ticks across pages
    Given a checkbox of 23 options with page size 10
    When  Space ticks option 1, Right moves to page 2, Space ticks option 11, Left returns, Enter confirms
    Then  each frame shows at most 10 options and "page 1/3" or "page 2/3", and the answer is options 1 and 11

  @S-menus-010
  Scenario: in line mode n and p change page and numbers stay global
    Given the same checkbox without a menu-capable terminal
    When  the user types "n", then "12", then an empty line
    Then  page 2 lists options 11-20 numbered 11-20, and the answer is option 12
  @S-menus-011
  Scenario: pasted text with broken UTF-8 is cleaned when it is read, never left to crash a later write
    Given the terminal hands input() a line whose bytes it could not decode (lone surrogates, as Python's surrogateescape gives them)
    When  the line is read
    Then  bytes that form a valid character are put back together ("\udce4\udcb8\udcad" becomes "中") and bytes that do not become "\ufffd"; the run's intake is written
  @S-menus-012
  Scenario: lines pasted at a prompt each keep their own prompt mark, and stay one entry per line
    Given a real terminal (POSIX) at a "›" prompt read line by line until "/done"
    When  the user pastes "第一行", "第二行", "第三行" in one go, plain or wrapped in bracketed-paste markers, then types "/done"
    Then  each line is echoed right after its own "› ", no "› › ›" piles up at the end, and the answers are the three lines, one each
  @S-menus-013
  Scenario: a terminal left in bracketed-paste mode sends no markers into the answers
    Given a real terminal (POSIX) that an earlier program left in bracketed-paste mode, at a "›" prompt read line by line until "/done"
    When  the user pastes "第一行", "第二行", "第三行" and types "/done"
    Then  the program turns the mode off before it reads, the answers are the three lines, one each, and "/done" ends the list
    And   a marker that still arrives ("\x1b[200~", "\x1b[201~") is dropped from the line it came with
  @S-menus-014
  Scenario: the colored prompt mark shows no raw color codes, whichever line editor Python was built with
    Given a real terminal (POSIX) and a Python whose input() goes through GNU readline or libedit
    When  a "›" prompt in color is read
    Then  the terminal shows "›" with no literal "[36m" or "[0m" around it, and the color codes reach input() marked as non-printing
  @S-menus-015
  Scenario: an article being entered has one prompt mark, however many lines it has
    Given a real terminal at the "provide content" question
    When  the user pastes or types an article of three lines, an empty line between two of them
    Then  "›" is shown once, before the article's first line; the other lines are indented with no "›", and the empty line stays in the article
  @S-menus-016
  Scenario: the arrow keys edit anywhere in the article until /next
    Given a real terminal at the "provide content" question with "第一行", "第二行" entered
    When  the user presses Up, Left, types "X", presses Down, End, types "Y"
    Then  the article is "第一X行" and "第二行Y"; Up on the first line and Down on the last stay in the article, and Backspace at a line's start joins it to the line above
  @S-menus-017
  Scenario: /next opens the next article with its own "›", /done ends, a pasted "/done" does not
    Given a real terminal at the "provide content" question
    When  the user enters an article, "/next" on its own line, a second article, then "/done" on its own line
    Then  two entries are returned, each shown once under its own "›" with its acknowledgement; "/next" and "/done" are in neither
    And   inside a bracketed paste, a "/done" or "/next" line is text of the article; Ctrl-D ends like "/done"; Esc changes nothing
  @S-menus-018
  Scenario: a real pseudo-terminal pastes a multi-line article, edits it with the arrow keys, then /next and /done
    Given the content editor running in a pty that brackets a paste
    When  "第一行\n\n第二行" is pasted, Up and a typed "X" edit it, "/next" is typed, then "https://example.com/a" and "/done"
    Then  the answers are "第一行X\n\n第二行" and "https://example.com/a"; the screen shows exactly two "›" marks
  @S-menus-019
  Scenario: versions to choose between are shown in full first, each fenced by its own rules
    Given versions "A 方案" with text "A 全文" and "B 方案" with text "B 全文"
    When  they are shown before a choice
    Then  each version is printed whole, opened by a rule of "═" naming it and closed by a rule naming its end, A before B
  @S-menus-020
  Scenario: a version taller than the terminal goes through the pager, one version at a time
    Given a real terminal 24 rows tall and a version of 100 lines
    When  it is shown before a choice
    Then  the pager receives that version alone, with its opening and closing rules and a hint that q goes back
    And   a version that fits is printed, and when the pager cannot start the version is printed instead
  @S-menus-021
  Scenario: the pager is told the text is UTF-8
    Given a terminal whose locale names no character set
    When  a version is paged
    Then  the pager runs with LESSCHARSET=utf-8, so "═" and Chinese show as text, not "<E2><95><90>"; a LESSCHARSET the user set is kept
```

## Must NOT
- @N-menus-001 piped or non-terminal input switches the terminal into raw/cbreak mode or expects arrow keys
- @N-menus-002 a line of an article being entered starts with "›" unless it is the article's first

## Revisions
- 2026-10-22 · +S-menus-001..008 +N-menus-001 · decision: none -- user chose stdlib arrow menus (option B) over adding questionary/prompt_toolkit: keeps zero runtime deps and the in-list custom entry
- 2026-10-25 · +S-menus-009..010 · decision: none -- user: the article list shows 10 a page with previous/next page
- 2026-11-06 · +S-menus-011 input is cleaned of lone surrogates when read (user: 評估 ant peer review 又出錯了 … UnicodeEncodeError: surrogates not allowed) · decision: none -- a bug fix at the input boundary
- 2026-12-07 · +S-menus-012 line input goes through readline so a multi-line paste is echoed one prompt per line (user: 在 > 之後貼長文(有換行)時，最後都會出現 > > > > > >) · decision: none -- a display bug fix at the input boundary
- 2026-12-07 · +S-menus-013 a terminal stuck in bracketed-paste mode: GNU readline joined the paste and "/done" into one answer, libedit (macOS) left "00~"/"01~" in it (measured on mac256) · decision: none -- the input boundary turns the mode off and drops raw markers
- 2026-12-07 · +S-menus-014 libedit in uv's Linux Python 3.13.15 drops ESC from the prompt, so "[36m› [0m" showed once readline was imported (S-menus-012); measured: GNU readline and that libedit honour \x01..\x02, macOS libedit prints them without color · decision: none -- color codes in the prompt are marked non-printing when a line editor reads it
- 2026-12-07 · +S-menus-015..018 +N-menus-002 ported from ant-pr-review S-menus-015..018: a multi-line content editor, one "›" per article, arrow keys edit the whole article, /next for the next, /done to end (user: 同樣的問題也修給 ant-peer-review-skill) · decision: none -- the same stdlib terminal code as the menus; prompt_toolkit lost for the dependency it adds
- 2026-12-07 · +S-menus-019..020 (user: 評估 ant-peer 出現如下選項時，應該要先把兩個版本的全文都列出，版本間要有明顯區隔，否則使用者不會知道這兩版本長什麼樣，無法選，同時看 ant-pr 是否也有類似問題) · decision: none -- one helper shows the texts; the pager is $PAGER or less -R, already on every terminal that has the menus
- 2026-12-07 · +S-menus-021 · decision: none -- walking S-menus-020 in a pty without LANG, less showed every "═" and Chinese character as "<E2><95><90>"
