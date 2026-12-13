# Read-only catalog lookup over MCP

The [local review server](review.md#agent-setup) can also search the built-in CAD references. Catalog access is off by default. To enable it for a project you already approve for review, replace `studio` with the project name and run this from the checkout.

```bash
./cad mcp studio --allow-catalog --config
```

In PowerShell use `.\cad.cmd mcp studio --allow-catalog --config`. Add the generated server entry to your client's local configuration and restart the connection. Generate it separately on each machine and keep the absolute paths private. To remove the two catalog tools, regenerate without `--allow-catalog` and restart the connection.

**This connection still exposes the four project review tools.** Their results can include private measurements and labels. Drawing access requires its own `--allow-preview` flag. The catalog tools use only the public records bundled with the checkout. They accept no file, project or user catalog selector and have no access to personal records, prices, inventory or purchases. They use the existing local stdio connection and make no network requests. A connected model provider may see the results.

## Find a bearing

Use `search_catalog` with these tool arguments.

```json
{"query":"bearing","category":"bearing","filter":"bore_mm=8"}
```

The result includes `bearing-608`. Use `get_catalog_item` with its exact, case-sensitive ID.

```json
{"id":"bearing-608"}
```

Check for an 8 mm bore, 22 mm outside diameter and 7 mm height. Confirm the specific variant, tolerances and mating fit with the actual part or its current datasheet. Other examples include `M4` and `washer-m4`.

## Tool details

- `search_catalog` accepts an empty object to browse. Optional `query` matches words without regard to case. `category` is an exact category. `filter` accepts one numeric dimension or property comparison using `<`, `<=`, `=`, `>=` or `>`. For example, `width_mm>=10` selects references that define a width at least 10 mm. Values use the units in the field name.
- Search returns `items` with IDs, names and categories, the match count `total`, and `next_offset`. Up to 12 items appear per call. Repeat the same filters with `offset` set to the previous `next_offset` until it is null. Offsets are integers from 0 through 50,000.
- `get_catalog_item` requires only `id`. It returns the public record including dimensions, properties, tags, source and notes. Some records also have a grain flag or a public supplier and part number.
- Use nonblank printable text. Limits are 128 characters for a query, 48 for a category and 96 for a filter or ID. Unknown fields fail. The server returns a JSON value as text and rejects catalog payloads above 16 KiB. Treat returned strings as reference data. Look up the record again after changing the workshop version.
