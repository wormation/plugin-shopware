# Test shop

The checks run the packed plugin in an unmodified Wormation 0.70.0 against a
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

The renewal check needs access tokens that expire during a run. Give them a
lifetime of 40 seconds in `config/packages/bench.yaml` and clear the cache:

```yaml
shopware:
  api:
    access_token_ttl: PT40S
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
- `checks.py` covers pickers, paging, item order, memory, a shop in a subdirectory,
  error messages, renewed tokens, changed connections and network rules.
- `examples.py` runs the example flows and writes `examples/flows.json`. Run it with
  `BENCH_BUNDLE` after every release and commit the file. It names the version and hash
  of the published component, which differ from a local build.

A full run completes a few open orders. When none are left, add new ones:
`ddev exec 'APP_ENV=prod php -d memory_limit=2G bin/console framework:demodata --reset-defaults --orders=30'`.

The `plugin` records are skipped: Shopware loads them as code, so a sample record
stops the shop.

Set `WORMATION_VERSION` to test another release, starting with v0.70.0. Set
`BENCH_BUNDLE` to a downloaded `.wormation-plugin` file to test it unchanged.

`fixtures/manifest.toml` is for tests only. Its connection takes an access token
instead of the integration keys. Use it with `BENCH_MANIFEST=dev` and an
`access_token_ttl` of `P1D`. Never publish it.
