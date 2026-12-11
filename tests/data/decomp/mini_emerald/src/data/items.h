// Synthetic items in pokeemerald's C layout (invented names and texts).
const struct Item gItems[] =
{
    [ITEM_NONE] =
    {
        .name = _("????????"),
        .itemId = ITEM_NONE,
        .price = 0,
        .description = sDummyDesc,
        .pocket = POCKET_ITEMS,
        .type = ITEM_USE_BAG_MENU,
    },

    [ITEM_TEST_TONIC] =
    {
        .name = _("TEST TONIC"),
        .itemId = ITEM_TEST_TONIC,
        .price = 300, // comment after a value
        .description = sTestTonicDesc,
        .pocket = POCKET_ITEMS,
        .type = ITEM_USE_PARTY_MENU,
    },

    /* a block comment, { with a brace } */
    [ITEM_ROUND_STONE] =
    {
        .name = _("ROUND STONE"),
        .itemId = ITEM_ROUND_STONE,
        .price = 0x40,
        .description = _("A stone that is\n"
                         "perfectly \"round\"."),
        .pocket = POCKET_KEY_ITEMS,
    },
};
