import json

from oxide_parse import T, compile, if_, paginate

REST_PAGES = {
    "https://api.example/items?page=1": (
        '{"items": ["alpha", "beta"]}',
        {"headers": {"link": '<https://api.example/items?page=2>; rel="next"'}},
    ),
    "https://api.example/items?page=2": (
        '{"items": ["gamma"]}',
        {"headers": {}},
    ),
}

rest_schema = paginate(
    T["items"],
    T.meta("headers")["link"].link_header("next"),
    max_pages=5,
)
rest_data = compile(rest_schema, backend="json").extract(
    REST_PAGES["https://api.example/items?page=1"],
    fetch=lambda url, **_: REST_PAGES[url],
)

GQL_PAGES = {
    None: '{"data": {"nodes": [{"id": 1}], "pageInfo": {"hasNextPage": true, "endCursor": "c1"}}}',
    "c1": '{"data": {"nodes": [{"id": 2}], "pageInfo": {"hasNextPage": false, "endCursor": null}}}',
}

gql_next = if_(
    T["data"]["pageInfo"]["hasNextPage"],
    {"url": "https://api.example/graphql", "cursor": T["data"]["pageInfo"]["endCursor"]},
    None,
)
gql_schema = paginate(T["data"]["nodes"], gql_next, max_pages=5)
gql_data = compile(gql_schema, backend="json").extract(
    GQL_PAGES[None],
    meta={"base_url": "https://api.example/graphql"},
    fetch=lambda url, cursor=None, **_: GQL_PAGES[cursor],
)

print(json.dumps({"rest_items": rest_data, "graphql_items": gql_data}, indent=2))
