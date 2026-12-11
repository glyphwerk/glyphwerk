// Synthetic items in pokeemerald-expansion's layout (invented names and texts).
#define I_PRICE GEN_LATEST

const struct Item gItemsInfo[] =
{
    [ITEM_NONE] =
    {
        .name = _("????????"),
        .price = 0,
        .description = sQuestionMarksDesc,
        .pocket = POCKET_ITEMS,
    },

    [ITEM_GLOW_BERRY] =
    {
        .name = ITEM_NAME("Glow Berry"),
        .pluralName = ITEM_PLURAL_NAME("Glow Berries"),
        .price = (I_PRICE >= GEN_7) ? 80 : 20,
        .description = COMPOUND_STRING(
            "A berry that shines\n"
            "softly at night."),
        .pocket = POCKET_BERRIES,
        .type = ITEM_USE_BAG_MENU,
    },
};
