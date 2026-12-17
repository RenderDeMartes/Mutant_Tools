#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "MutantRigLibrary.generated.h"

class UControlRigShapeLibrary;
class USkeletalMesh;

/** What the importer (Content/Python/mutant_usd_unreal.py) cannot do from Python. */
UCLASS()
class MUTANTUSD_API UMutantRigLibrary : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	/** Adds a control shape drawn with lines, as thin tubes. Edges holds two point indices per line. */
	UFUNCTION(BlueprintCallable, Category = "Mutant")
	static bool AddLineShape(UControlRigShapeLibrary* Library, FName Name, const TArray<FVector>& Points,
							 const TArray<int32>& Edges, float Thickness);

	/** Makes a shape library draw with the materials of another one and forget its shapes. */
	UFUNCTION(BlueprintCallable, Category = "Mutant")
	static void StartShapeLibrary(UControlRigShapeLibrary* Library, const UControlRigShapeLibrary* Source);

	/** Tells the skeleton of a mesh which curves move its morph targets. Returns their names. */
	UFUNCTION(BlueprintCallable, Category = "Mutant")
	static TArray<FName> AddMorphCurves(USkeletalMesh* Mesh);
};
