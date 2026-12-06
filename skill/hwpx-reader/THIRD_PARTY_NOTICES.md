# Third-Party Notices

## jkf87/hwpx-skill

- Source: https://github.com/jkf87/hwpx-skill
- License: MIT (declared in the repository README; copyright holder: jkf87)

`references/gonmun-rules.md` summarizes and adapts the public-document writing rules in
`references/gonmunseo-2025-writing-rules.md`, and the rule list of `scripts/hwpx_analyze.py`
(`check`) was informed by the rule set of `scripts/gonmun_lint.py` in that repository.
The regular expressions, the HWPX parser, and all other code in this skill were written
independently; no upstream source file is copied.

In the hwpx-writer skill, `templates/report.hwpx` was derived from the sample document
`assets/gyehoek-reference.hwpx` of that repository: its paragraph, character and table
styles were kept, while all body text was replaced with placeholders and the embedded
images were removed (see `tools/build_templates.py` in the hwpx-helper repository).

The MIT license permits use, modification, and redistribution provided that the copyright
and permission notice are retained:

    Copyright (c) jkf87

    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.

## canine89/hwpxskill

- Source: https://github.com/canine89/hwpxskill
- License: none published at the time of writing

Only general design ideas were considered (reading OWPML XML directly, listing editable
slots, detecting leftover placeholders). No code or text from this repository is copied.
