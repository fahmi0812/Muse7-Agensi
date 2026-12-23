"""Anime studio reference catalog: 10 representative titles per studio.

Shown at the style-choice step so users pick by work they know.
Names/titles are for choosing only; generation prompts use the
style description, never copied designs, characters, or logos.

VISUAL RULE (user correction 2026-12-23): a text list is NOT enough.
At the style-choice step the agent MUST show actual reference images:
the 10 representative anime shown ONE BY ONE as individual photos
(one photo per title, key visual / poster, labeled 1-10 with the
title), not collapsed into a single grid/contact sheet, so the user
picks from what each design really looks like. Never present studio
choices as names/titles only or as one combined grid image.

STYLE APPLICATION RULE: the chosen studio is a production design
language, not a label. Apply it as TV-anime production design:
clean simple character designs that can be redrawn consistently,
flat cel shading (one shadow), clean lineart, limited but colorful
palette, simple lived-in painted backgrounds matching the location,
breathing space, effects/glow only during action. FORBIDDEN:
glossy AI splash-art / gacha look, marble-hall luxury backgrounds,
excess gold ornament, permanent glow, hyper-detailed artificial
rendering. If a generated sheet looks like AI splash art, it fails
the studio choice and must be redone as a plain production model
sheet before proceeding.
"""
STUDIO_CATALOG = {
 "Studio Ghibli": ("pastoral_lukis_hangat", ["Spirited Away","My Neighbor Totoro","Princess Mononoke","Howl's Moving Castle","Kiki's Delivery Service","Ponyo","Castle in the Sky","Whisper of the Heart","The Wind Rises","Arrietty"]),
 "ufotable": ("aksi_sinematik_cahaya", ["Demon Slayer","Fate/stay night: Unlimited Blade Works","Fate/Zero","Tales of Zestiria the X","God Eater","Katsugeki/Touken Ranbu","The Garden of Sinners","Tales of Symphonia","Minori Scramble","Witch on the Holy Night"]),
 "MAPPA": ("aksi_sinematik_cahaya", ["Jujutsu Kaisen","Chainsaw Man","Attack on Titan Final Season","Hell's Paradise","Vinland Saga S2","Mob Psycho 100 III","Yuri on Ice","Dororo","Banana Fish","The God of High School"]),
 "Kyoto Animation": ("slice_of_life_lembut", ["Violet Evergarden","A Silent Voice","K-On!","Hyouka","Clannad","Free!","Sound! Euphonium","Miss Kobayashi's Dragon Maid","Tamako Market","Liz and the Blue Bird"]),
 "Shaft": ("duel_dialog_simbolik", ["Monogatari Series","Puella Magi Madoka Magica","March Comes in Like a Lion","Arakawa Under the Bridge","Nisekoi","Sayonara Zetsubou Sensei","Hidamari Sketch","Ef: A Tale of Memories","Maria Holic","Assault Lily Bouquet"]),
 "A-1 Pictures": ("manhwa_webtoon_gelap", ["Solo Leveling","Sword Art Online","Your Lie in April","Erased","Fairy Tail","Blue Exorcist","Anohana","Kaguya-sama: Love is War","86","Mashle"]),
 "Trigger": ("anime_full_colorful", ["Kill la Kill","Gurren Lagann (Gainax)","Little Witch Academia","Promare","Cyberpunk: Edgerunners","Delicious in Dungeon","SSSS.Gridman","SSSS.Dynazenon","BNA","Darling in the Franxx"]),
 "Wit Studio": ("anime_full_colorful", ["Attack on Titan S1-3","Spy x Family","Vinland Saga","Ranking of Kings","Great Pretender","Vivy","Kabaneri of the Iron Fortress","The Ancient Magus' Bride","After the Rain","Bubble"]),
 "Science SARU": ("watercolor_lembut", ["Devilman Crybaby","Ping Pong the Animation","Keep Your Hands Off Eizouken!","The Tatami Galaxy","Dandadan","Scott Pilgrim Takes Off","Heike Monogatari","Japan Sinks 2020","Lu Over the Wall","The Night Is Short, Walk On Girl"]),
 "CoMix Wave": ("watercolor_lembut", ["Your Name","Weathering with You","Suzume","5 Centimeters per Second","The Garden of Words","Voices of a Distant Star","The Place Promised in Our Early Days","Children Who Chase Lost Voices","Cross Road","Someone's Gaze"]),
 "CloverWorks": ("anime_full_colorful", ["Spy x Family","Bocchi the Rock!","Horimiya","The Promised Neverland","Rascal Does Not Dream","My Dress-Up Darling","Frieren (Madhouse)","Wonder Egg Priority","Shadows House","Wind Breaker"]),
 "Madhouse": ("manhwa_webtoon_gelap", ["Frieren","Hunter x Hunter","One Punch Man S1","Death Note","Overlord","No Game No Life","Cardcaptor Sakura","Paprika","Perfect Blue","Trigun"]),
 "Bones": ("aksi_sinematik_cahaya", ["Fullmetal Alchemist: Brotherhood","My Hero Academia","Mob Psycho 100","Cowboy Bebop (Sunrise)","Noragami","Bungo Stray Dogs","Eureka Seven","Soul Eater","Carole & Tuesday","SK8 the Infinity"]),
 "Toei Animation": ("chibi_lucu", ["One Piece","Dragon Ball","Sailor Moon","Digimon Adventure","Pretty Cure","Slam Dunk","Saint Seiya","GeGeGe no Kitaro","World Trigger","Dragon Quest: Dai"]),
 "P.A. Works": ("slice_of_life_lembut", ["Shirobako","Angel Beats!","Hanasaku Iroha","A Lull in the Sea","Charlotte","Sakura Quest","Akiba Maid War","Ya Boy Kongming!","Buddy Daddies","Skip and Loafer"]),
 "David Production": ("duel_dialog_simbolik", ["JoJo's Bizarre Adventure","Fire Force","Cells at Work!","Undead Unluck","Planet With","Level E","Ben-To","Inu x Boku SS","Ristorante Paradiso","Ensemble Stars"]),
 "Pierrot": ("anime_full_colorful", ["Black Clover","Naruto","Bleach","Tokyo Ghoul","Yu Yu Hakusho","Great Teacher Onizuka","Boruto","Akudama Drive","Kingdom","Urusei Yatsura (2022)"]),
}
