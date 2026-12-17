#pragma once

#include "CoreMinimal.h"
#include "UObject/Object.h"
#include "MutantRigAsset.generated.h"

/** A bone that follows a joint of the rig. */
USTRUCT(BlueprintType)
struct MUTANTUSD_API FMutantRigJoint
{
	GENERATED_BODY()

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Mutant")
	FName Bone;

	/** Inverse of the joint's world matrix in the bind pose, in Maya axes. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Mutant")
	FMatrix BindInverse = FMatrix::Identity;
};

/** An animation channel of the Control Rig that feeds an input of the rig. */
USTRUCT(BlueprintType)
struct MUTANTUSD_API FMutantRigChannel
{
	GENERATED_BODY()

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Mutant")
	FName Channel;

	/** Maya plug, "node.attribute". */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Mutant")
	FString Input;

	/** From the units of the channel to those of the rig: angles are shown in degrees. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Mutant")
	double Scale = 1.0;
};

/** A curve of the Control Rig, the weight of a morph target, that the rig moves. */
USTRUCT(BlueprintType)
struct MUTANTUSD_API FMutantRigShape
{
	GENERATED_BODY()

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Mutant")
	FName Curve;

	/** Output of the rig, "node.attribute". */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Mutant")
	FString Output;
};

/** A rig exported from Mutant Tools, compiled. The Mutant Solve node runs it. */
UCLASS(BlueprintType)
class MUTANTUSD_API UMutantRigAsset : public UObject
{
	GENERATED_BODY()

public:
	/** Made by mutant_usd/program.py */
	UPROPERTY()
	TArray<uint8> Program;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Mutant")
	TArray<FMutantRigJoint> Joints;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Mutant")
	TArray<FMutantRigChannel> Channels;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Mutant")
	TArray<FMutantRigShape> Shapes;

	/** Of the Maya scene. Something that moves by itself, like a breath, counts time in its frames. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Mutant")
	double FramesPerSecond = 24.0;

	/** Reads a compiled rig from disk into this asset. */
	UFUNCTION(BlueprintCallable, Category = "Mutant")
	bool LoadProgram(const FString& Path);
};
