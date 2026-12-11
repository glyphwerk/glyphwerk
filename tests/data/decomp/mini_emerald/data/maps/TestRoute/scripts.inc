TestRoute_MapScripts::
	.byte 0

TestRoute_EventScript_Mira::
	trainerbattle_single TRAINER_MIRA_1, TestRoute_Text_MiraIntro, TestRoute_Text_MiraDefeat
	msgbox TestRoute_Text_MiraAfter, MSGBOX_AUTOCLOSE
	msgbox gText_TestBring, MSGBOX_DEFAULT
	msgbox gText_TestColor, MSGBOX_DEFAULT
	end

TestRoute_Text_MiraIntro:
	.string "These rocks are mine!$"

TestRoute_Text_MiraDefeat:
	.string "Crumbled like gravel...$"

TestRoute_Text_MiraAfter:
	.string "I'll climb higher next time.$"
