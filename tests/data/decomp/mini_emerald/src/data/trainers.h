// Synthetic trainers in pokeemerald's C layout, both party styles.
const struct Trainer gTrainers[] = {
    [TRAINER_NONE] =
    {
        .partyFlags = 0,
        .trainerClass = TRAINER_CLASS_PKMN_TRAINER_1,
        .trainerPic = TRAINER_PIC_HIKER,
        .trainerName = _(""),
        .items = {},
        .doubleBattle = FALSE,
        .aiFlags = 0,
        .partySize = 0,
        .party = {.NoItemDefaultMoves = NULL},
    },

    [TRAINER_MIRA_1] =
    {
        .trainerClass = TRAINER_CLASS_HIKER,
        .trainerPic = TRAINER_PIC_HIKER,
        .trainerName = _("MIRA"),
        .items = {ITEM_TEST_TONIC, ITEM_NONE, ITEM_NONE, ITEM_NONE},
        .doubleBattle = FALSE,
        .aiFlags = AI_SCRIPT_CHECK_BAD_MOVE,
        .party = NO_ITEM_DEFAULT_MOVES(sParty_Mira1),
    },

    [TRAINER_JON_AND_LIV] =
    {
        .trainerClass = TRAINER_CLASS_TWINS,
        .trainerPic = TRAINER_PIC_TWINS,
        .trainerName = _("JON & LIV"),
        .items = {},
        .doubleBattle = TRUE,
        .aiFlags = 0,
        .partySize = ARRAY_COUNT(sParty_JonAndLiv),
        .party = {.ItemCustomMoves = sParty_JonAndLiv},
    },
};
