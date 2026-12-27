# Test shop

The checks run the packed plugin in an unmodified Wormation 0.68.0 against a
local Shopware. Nothing here needs an account or costs money.

You need Docker, [ddev](https://ddev.com), Python 3.11 or later, and a
`../../wormation` checkout with installed `admin-ui` packages for its API client.

## 1. Create the shop

Follow the [ddev quickstart for Shopware](https://docs.ddev.com/en/stable/users/quickstart/#shopware)
in `bench/shop`, with this project name and version, then add demo data:

```sh
mkdir -p bench/shop && cd bench/shop
ddev config --project-name=plugin-shopware-bench --project-type=shopware6 --docroot=public
ddev start
ddev composer create-project shopware/production:6.7.17.1
ddev composer require shopware/dev-tools
ddev exec php bin/console system:install --basic-setup
ddev exec 'APP_ENV=prod php -d memory_limit=2G bin/console framework:demodata'
```

Set `APP_ENV="prod"` in `.env.local`. ddev resets it to `dev` on every start, and
Shopware then answers some requests differently.

The development package uses an access token directly. Give it a lifetime of one
day in `config/packages/bench.yaml`:

```yaml
shopware:
  api:
    access_token_ttl: P1D
```

Create an integration with administrator rights and write its keys to
`bench/.state/integration`, which Git ignores:

```
SHOPWARE_ACCESS_KEY_ID=…
SHOPWARE_SECRET_ACCESS_KEY=…
```

## 2. Run the checks

```sh
just bench-up
just live
```

- `live.py` runs every operation and writes `live-checks.json`. `refused.json` lists
  the operations Shopware rejects in this shop, with the expected answer.
- `checks.py` covers pickers, paging, item order, memory, a shop in a subdirectory
  and error messages.
- `examples.py` runs the example flows and writes `examples/flows.json`.

The `plugin` records are skipped: Shopware loads them as code, so a sample record
stops the shop.

`fixtures/manifest.toml` is for tests only. Its connection takes an access token
instead of the integration keys. Never publish it.

## 3. Test the release manifest

This needs a Wormation version with `token_path`. Set its version and checkout
for every command, including `just bench-up`:

```sh
export BENCH_MANIFEST=release WORMATION_VERSION=… WORMATION_CHECKOUT=…
```

The connections then sign in with the integration keys. `checks.py` also tests
renewed tokens, changed connections and network rules. Set `access_token_ttl` to
`PT40S` in the shop first and clear its cache. The renewal check needs tokens
that expire during a run.
