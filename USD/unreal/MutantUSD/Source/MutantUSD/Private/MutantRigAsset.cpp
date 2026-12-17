#include "MutantRigAsset.h"

#include "Misc/FileHelper.h"
#include "mrig.h"

bool UMutantRigAsset::LoadProgram(const FString& Path)
{
	TArray<uint8> Data;
	mrig::Program Test;
	if (!FFileHelper::LoadFileToArray(Data, *Path) || !Test.load(Data.GetData(), Data.Num()))
	{
		return false;
	}
	Program = MoveTemp(Data);
	MarkPackageDirty();
	return true;
}
