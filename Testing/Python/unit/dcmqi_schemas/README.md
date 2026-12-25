# dcmqi schemas

Unmodified copies of three files from [dcmqi](https://github.com/QIICR/dcmqi),
`doc/schemas/`, at commit `5078966231bbf146089b248ec20052e2e5c299fa`.
Their licence is in `LICENSE.txt`.

`test_terminology_assets.py` validates our terminology against them. They are
kept here because `jsonschema` downloads a linked schema again for every link
it follows: 69 downloads per run, and one refused download failed the test.
