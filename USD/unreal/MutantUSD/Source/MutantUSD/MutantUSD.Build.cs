using System.IO;
using UnrealBuildTool;

public class MutantUSD : ModuleRules
{
	public MutantUSD(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
		PublicDependencyModuleNames.AddRange(new string[] { "Core", "CoreUObject", "Engine", "AnimationCore", "RigVM", "ControlRig" });
		PrivateDependencyModuleNames.AddRange(new string[] { "MeshDescription", "StaticMeshDescription" });
		// mrig.h: package.py puts it in Private; in the repository it is the one the Python library is built from
		if (!File.Exists(Path.Combine(ModuleDirectory, "Private", "mrig.h")))
		{
			PrivateIncludePaths.Add(Path.GetFullPath(Path.Combine(ModuleDirectory, "../../../../native")));
		}
	}
}
