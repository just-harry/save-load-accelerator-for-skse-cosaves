
/+ SPDX-LICENSE-IDENTIFIER: 0BSD +/

module game;

public import game.target;


enum GameArchetype : ubyte
{
	ae7_104,
	ae7_99,
	ae1170,
	ae1130,
	ae640,
	ae353,
	se,
	vr,
	gog,
	gog659,
}


enum GameArchetype targetedGameArchetype = __traits(getMember, GameArchetype, targetedGameTag);


/+ The tag used for SKSE-specific offsets and versioning, which differs from `targetedGameTag`
   only when more than one version of SKSE is supported for a version of the game. +/
static if (is(typeof(targetedSKSEOverrideTag) : string))
{
	enum string targetedSKSETag = targetedSKSEOverrideTag;
}
else
{
	enum string targetedSKSETag = targetedGameTag;
}


enum immutable(Char[]) targetedGameVersionFriendlyString (Char) = targetedGameVersionString[0 .. $ - 2];

