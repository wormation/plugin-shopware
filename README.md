# Shopware for Wormation

Connect Wormation flows to a Shopware 6 shop through the Admin API. Read and
change products, orders, customers, documents, media and every other record type
the API offers. No code needed.

- **32 nodes**, one per topic: Product, Order, Customer, Delivery, Payment and more
- **1,104 of 1,115 documented endpoints**. [All operations](OPERATIONS.md), including
  the 11 exceptions and their reasons
- **Pickers** for products, orders, tax rates, languages, statuses and other records
- Needs Wormation 0.70.0 or later on the server and all workers
- Tested with Shopware 6.7.17.1 and Wormation 0.70.0. [Check results](live-checks.json)

![Flow that finds paid orders and marks them as shipped](docs/images/ship-orders-light.png)

## Set up

1. In the Shopware administration, open **Settings → System → Integrations** and
   choose **Add integration**.
2. Leave **Administrator** off and assign a role with the
   [permissions](#permissions) your flows need.
3. Copy the access key ID and the secret access key. Shopware shows the secret once.
4. In Wormation, install the plugin and approve the nodes you want to use.
5. Create a **Shopware** connection:

   | Field | Value |
   |---|---|
   | API base URL | Address of the shop with `/api`, such as `https://shop.example.com/api` |
   | Access key ID | From step 3 |
   | Secret access key | From step 3 |

6. Choose **Test connection**. It reads the Shopware version.

The address needs HTTPS. A shop in a subdirectory works too, such as
`https://example.com/shop/api`. For a shop in a private network, a Wormation
administrator has to allow that network.

### Permissions

A role needs one permission per record type and action, named
`<record type>:<action>`. The actions are `read`, `create`, `update` and `delete`.

| Task | Permissions |
|---|---|
| Read products | `product:read` |
| Update stock and prices | `product:read`, `product:update` |
| Read orders with customer and items | `order:read`, `order_customer:read`, `order_line_item:read` |
| Change an order status | `order:read`, `order:update`, `state_machine_history:create`, `state_machine_state:read` |
| Use the language picker | `language:read` |

Included records need their own `read` permission. If one is missing, the error
names it: `missing permissions product:read`.

Pickers are optional. Wormation asks for each one separately as
`choices:<field>`. Without a picker, enter the ID.

## Use

Choose a **Resource** and an **Operation**.

![Update step for the stock of products](docs/images/update-stock-light.png)

| Operation | Result |
|---|---|
| Get many | One item per record. Filter with form fields, or add your own filters |
| Get one | One item |
| Search with JSON | One page, with any Shopware search criteria |
| Calculate | Count, sum, average, lowest, highest or records by value |
| Create, Update | The saved record |
| Delete | `{"id": "…", "deleted": true}` |

Many nodes have more, such as **Change order status**, **Create a document** or
**Reserve the next number**.

**Filters.** Enter a field name, optionally with a comparison, and a value:

| Field | Value | Meaning |
|---|---|---|
| `active` | `true` | Equal |
| `price >=` | `10` | Also `>`, `<`, `<=` and `!=` |
| `name ~` | `linen` | Contains |
| `productNumber in` | `A-1, A-2` | One of |
| `customer.email` | `ada@example.com` | Field of a related record |
| `ean` | `null` | Empty |

**Related records.** Enter `lineItems, deliveries.stateMachineState` under
**Include related records**.

**Prices.** Enter the gross price and either the net price or the tax percentage.
The plugin never guesses a tax rate.

**IDs.** The plugin creates the ID of a new record before it sends it. If the
answer gets lost, the error names the ID. Check that record before you repeat the step.

**Files.** Use **Shopware · Download** and **Shopware · Upload**. A download of a
public media file returns its `url`, because Shopware redirects to it.

**Twig.** Braces in JSON fields are read as Wormation expressions. Take Twig code
from an earlier step. The email fields **HTML content**, **Plain text content** and
**Template parts** are sent as written.

## Examples

[`examples/flows.json`](examples/flows.json) contains four flows. Steps that write
are turned off. Import the file, choose your connection and check the steps first.
The file needs plugin version 1.0.0. Use this copy, because the one in the `v1.0.0`
tag belongs to a release candidate and cannot be imported.

| Flow | Steps |
|---|---|
| New orders | Lists open orders with customer and items, newest first |
| Products low on stock | Lists active products with a stock below 10 |
| Update stock | Writes the stock from a list of product IDs |
| Ship paid orders | Finds paid orders that are not shipped, then marks their delivery as shipped |

## Limits

| Limit | Value |
|---|---|
| Records per request | 500 |
| Requests per item with **Return all** | 100, so 50,000 records at 500 per request |
| Answer of one request | 10 MB |
| Result of one item | 16 MB |
| Upload | 5 MB per file |
| Download | 64 MB per file |

Shopware also limits **Search with JSON** to 500 records per page.

## Troubleshooting

| Message | Solution |
|---|---|
| `the service rejected the sign-in (401)` | Check the access key ID. Create a new secret in the integration and enter it in the connection |
| `the service rejected the sign-in (400)` or `invalid token response` | Check the API base URL. It usually ends in `/api` |
| `rejected the token request (429)` | Shopware limits sign-ins. Wait a minute, then run the step again |
| `rejected the token request (503)` | The shop is down or in maintenance mode. Try again later |
| `HTTP 403 … missing permissions product:read` | Add the named permission to the role of the integration |
| `HTTP 403 … Shopware does not offer this through its API` | Shopware blocks this record type for every integration |
| `Integrations cannot do this. It needs a signed-in Shopware user` | Do this step in the Shopware administration |
| `The API base URL usually ends in /api` | Add `/api` to the address in the connection |
| `Shopware redirected the request` | Use the final address, for example with or without `www` |
| `HTTP 404 … Check the Shopware version` | Your Shopware version does not have this operation |
| `HTTP 412 … Check the language or version ID` | Choose a language of this shop |
| `HTTP 429` | Wait a minute. Process fewer items at once |
| `The answer is larger than 10 MB` | Lower **Records per request**, or fill in **Only these fields** |
| `The change may have been saved` | Look up the named record before you run the step again |
| No answer from a shop in a private network | Ask a Wormation administrator to allow the network |

The pickers for payments and deliveries show dates. Choose the order first to see
only its entries.

`product-search-keyword` and `product-keyword-dictionary` records cannot be read,
updated or deleted one by one, because Shopware expects a two-part ID there. Use
**Shopware · Sync** for them.

## Development

See [AGENTS.md](AGENTS.md) for the source layout and checks, and
[bench/README.md](bench/README.md) for the test shop.

[Report a problem](https://github.com/wormation/plugin-shopware/issues) with the
Shopware version, the operation and the error message. Leave out access keys.

## License

[MIT](LICENSE). Shopware is a trademark of shopware AG. This plugin is an
independent project. The icon comes from [Simple Icons](https://simpleicons.org).
