TestTown_MapScripts::
	.byte 0

TestTown_EventScript_OldWoman::
	lock
	faceplayer
	goto_if_set FLAG_TEST_DONE, TestTown_EventScript_OldWomanAfter
	msgbox TestTown_Text_WelcomeTraveler, MSGBOX_DEFAULT
	release
	end

TestTown_EventScript_OldWomanAfter::
	msgbox TestTown_Text_SafeTrip, MSGBOX_DEFAULT
	release
	end

TestTown_EventScript_Boy::
	msgbox TestTown_Text_BoyRunsFast, MSGBOX_NPC
	end

TestTown_EventScript_Sign::
	msgbox TestTown_Text_TownSign, MSGBOX_SIGN
	end

TestTown_EventScript_Gate::
	lockall
	msgbox TestTown_Text_WaitPlease, MSGBOX_DEFAULT
	releaseall
	end

TestTown_Text_WelcomeTraveler:
	.string "Welcome, traveler!\n"
	.string "Our town is small, but warm.$"

TestTown_Text_SafeTrip:
	.string "Have a safe trip, {PLAYER}!$"

TestTown_Text_BoyRunsFast:
	.string "I can run faster than anyone in this whole little town, believe me!$"

TestTown_Text_TownSign:
	.string "TEST TOWN\n"
	.string "A quiet place by the sea$"

TestTown_Text_WaitPlease:
	.string "Wait! Don't go yet.\p"
	.string "You'll need {STR_VAR_1} first.$"
